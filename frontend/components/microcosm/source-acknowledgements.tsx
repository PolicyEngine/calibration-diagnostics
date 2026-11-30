// Each distinct acknowledgement a page's sources carry (bundle text, from
// sourceAcknowledgements), shown once on the page. Renders nothing when no
// source carries one.
export function SourceAcknowledgements({ texts }: { texts: readonly string[] }) {
  if (!texts.length) return null;
  return (
    <section
      aria-label="Acknowledgement"
      className="rounded-lg border border-border bg-card px-4 py-3 text-xs text-muted-foreground"
    >
      <p className="font-medium text-foreground">Acknowledgement</p>
      {texts.map((text) => (
        <p key={text} className="mt-1">
          {text}
        </p>
      ))}
    </section>
  );
}
