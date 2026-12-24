// Provenance note: render the release's own description verbatim whenever the
// artifact carries one, after any correction published for that release.
// Releases with neither render nothing.
export function ArtifactDescriptionBanner({
  description,
  correction,
}: {
  description?: string | null;
  correction?: string | null;
}) {
  const hasDescription = Boolean(description?.trim());
  const hasCorrection = Boolean(correction?.trim());
  if (!hasDescription && !hasCorrection) return null;

  return (
    <div
      role="note"
      className="rounded-lg border border-border/80 bg-card px-4 py-3 shadow-[var(--elev-1)]"
    >
      <p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
        Provenance
      </p>
      {hasCorrection ? (
        <p className="mt-1 text-sm text-foreground">{correction}</p>
      ) : null}
      {hasDescription ? (
        <p className="mt-1 text-sm text-muted-foreground">{description}</p>
      ) : null}
    </div>
  );
}
