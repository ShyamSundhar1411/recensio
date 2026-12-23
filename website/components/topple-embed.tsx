/**
 * TOPPLE SCENE SLOT: one embedded, interactive Topple scene on the home page.
 *
 * Pass the scene's embed address, e.g. `https://topple.shyamsundhar.com/embed/<scene>`. With no
 * `src` nothing is rendered, so the home page is complete without a scene.
 */
export function ToppleEmbed({
  src,
  title = 'Interactive diagram',
  caption,
  aspect = '16 / 9',
  inline = false,
}: {
  src?: string;
  title?: string;
  caption?: string;
  aspect?: string;
  /** inside a docs page: no outer width or padding of its own */
  inline?: boolean;
}) {
  if (!src) return null;
  return (
    <figure className={inline ? 'not-prose my-6 w-full' : 'mx-auto w-full max-w-5xl px-6'}>
      <div
        className="overflow-hidden rounded-2xl border border-fd-border bg-fd-card shadow-sm"
        style={{ aspectRatio: aspect }}
      >
        <iframe
          src={src}
          title={title}
          loading="lazy"
          className="size-full border-0"
          allow="fullscreen"
          referrerPolicy="strict-origin-when-cross-origin"
        />
      </div>
      {caption ? (
        <figcaption className="mt-3 text-center text-sm text-fd-muted-foreground">{caption}</figcaption>
      ) : null}
    </figure>
  );
}
