import { creditSegments } from "@/lib/cross-dataset/presentation";

// A source's full credit, with "CC BY 4.0" linked to the licence and the
// report linked to its address when known (creditSegments).
export function SourceCredit({
  text,
  reportUrl,
  className,
}: {
  text: string;
  reportUrl?: string;
  className?: string;
}) {
  return (
    <span className={className}>
      {creditSegments(text, reportUrl).map((segment, index) =>
        segment.href ? (
          <a
            key={index}
            href={segment.href}
            target="_blank"
            rel="noreferrer"
            className="underline decoration-border underline-offset-2 hover:text-primary"
          >
            {segment.text}
          </a>
        ) : (
          <span key={index}>{segment.text}</span>
        ),
      )}
    </span>
  );
}
