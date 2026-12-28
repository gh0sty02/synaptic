import OpenAI from 'openai';

export const runtime = 'nodejs';

const client = new OpenAI({
  baseURL: `${process.env.FASTAPI_URL ?? 'http://localhost:8000'}/v1`,
  apiKey: 'unused', // the SDK insists on a key
  // Without this the SDK sends the key as a Bearer token, which the backend refuses.
  defaultHeaders: { Authorization: null },
  // A retried question would be counted twice against the guest limit.
  maxRetries: 0,
});

type ChatRequestBody = {
  messages: { role: 'user' | 'assistant'; content: string }[];
  session_id: string;
};

export async function POST(request: Request) {
  const { messages, session_id }: ChatRequestBody = await request.json();

  const upstream = await client.chat.completions.create(
    {
      model: 'synaptic',
      messages,
      stream: true,
      // Spread keeps session_id past the SDK's strict body typing
      ...{ session_id },
    },
    { signal: request.signal },
  );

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
