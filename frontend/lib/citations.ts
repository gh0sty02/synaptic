export type Source = {
  title: string | null;
  url: string;
  score: number | null;
};

export type Citation = {
  index: number;
  title: string;
  url: string;
  domain: string;
  score: number | null;
};

export function toCitations(sources: Source[]): Citation[] {
  return sources.map((source, position) => ({
    index: position + 1,
    title: source.title ?? source.url,
    url: source.url,
    domain: new URL(source.url).hostname,
    score: source.score,
  }));
}
