import OpenAI from 'openai';

export const runtime = 'nodejs';

const client = new OpenAI({
  baseURL: `${process.env.FASTAPI_URL ?? 'http://localhost:8000'}/v1`,
  apiKey: 'dummy',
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
          const token = chunk.choices[0]?.delta?.content ?? '';
          if (token) controller.enqueue(encoder.encode(token));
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
    headers: { 'Content-Type': 'text/plain; charset=utf-8' },
  });
}
