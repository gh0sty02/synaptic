import OpenAI from 'openai';

export const runtime = 'nodejs';

const client = new OpenAI({
  baseURL: `${process.env.FASTAPI_URL ?? 'http://localhost:8000'}/v1`,
  apiKey: 'unused', // the SDK insists on a key
  // Without this the SDK sends the key as a Bearer token, which the backend refuses.
  defaultHeaders: {
    Authorization: null,
    // Proves to FastAPI that this is our server, so it can believe X-Client-IP.
    'X-Internal-Key': process.env.INTERNAL_API_KEY ?? '',
  },
  // A retried question would be counted twice against the guest limit.
  maxRetries: 0,
});

type ChatRequestBody = {
  messages: { role: 'user' | 'assistant'; content: string }[];
  session_id: string;
};

export async function POST(request: Request) {
  const { messages, session_id }: ChatRequestBody = await request.json();

  // Set by the proxy in front of Next.js. The guest question limit counts by it.
  const clientAddress =
    request.headers.get('x-forwarded-for')?.split(',')[0].trim() ||
    request.headers.get('x-real-ip');

  let upstream;
  try {
    upstream = await client.chat.completions.create(
      {
        model: 'synaptic',
        messages,
        stream: true,
        // Spread keeps session_id past the SDK's strict body typing
        ...{ session_id },
      },
      {
        signal: request.signal,
        headers: clientAddress ? { 'X-Client-IP': clientAddress } : {},
      },
    );
  } catch (err) {
    if (err instanceof OpenAI.APIError && err.status) {
      // FastAPI's refusals carry a message meant for the person chatting.
      const { message } = (err.error ?? {}) as { message?: string };
      return Response.json({ error: message }, { status: err.status });
    }
    throw err;
  }

  const encoder = new TextEncoder();
  const stream = new ReadableStream<Uint8Array>({
    async start(controller) {
      try {
        for await (const chunk of upstream) {
          const choice = chunk.choices[0];
          const token = choice?.delta?.content ?? '';
          if (token) {
            controller.enqueue(encoder.encode(`${JSON.stringify({ token })}\n`));
          }
          const sources = (chunk as { citations?: unknown }).citations;
          if (Array.isArray(sources) && sources.length > 0) {
            controller.enqueue(
              encoder.encode(`${JSON.stringify({ sources })}\n`),
            );
          }
          if (choice?.finish_reason === 'content_filter') {
            controller.enqueue(
              encoder.encode(`${JSON.stringify({ withdrawn: true })}\n`),
            );
          }
        }
      } catch (err) {
        if (!request.signal.aborted) {
          controller.error(err);
          return;
        }
      }
      controller.close();
    },
  });

  return new Response(stream, {
    headers: { 'Content-Type': 'application/x-ndjson; charset=utf-8' },
  });
}
