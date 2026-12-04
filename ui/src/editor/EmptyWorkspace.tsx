import styles from "./EmptyWorkspace.module.css";

function drawContours(context: CanvasRenderingContext2D, x: number, y: number, angle: number, spacing: number) {
  const hill = new Path2D("M-1 0C-1-.55-.45-.63-.05-.55C.35-.48.58-.76.91-.27C1.24.22.7.63.26.57C-.18.51-.25.75-.69.44C-.9.3-1 .16-1 0Z");
  context.save();
  context.translate(x, y);
  context.rotate(angle);
  context.strokeStyle = "rgba(117, 153, 143, .25)";
  for (let ring = 1; ring <= 13; ring += 1) {
    const radius = ring * spacing;
    context.save();
    context.scale(radius, radius);
    context.lineWidth = (ring % 4 === 0 ? 1.8 : 1) / radius;
    context.stroke(hill);
    context.restore();
  }
  context.restore();
}

function drawBackdrop(canvas: HTMLCanvasElement | null) {
  const context = canvas?.getContext("2d");
  if (!canvas || !context) return;
  context.clearRect(0, 0, canvas.width, canvas.height);
  drawContours(context, 262, 170, -.42, 33);
  drawContours(context, 833, 565, -.55, 27);

  const road = new Path2D("M-24 618C132 557 204 589 319 533C392 498 361 429 434 403C510 375 555 463 644 399C728 338 636 281 717 219C779 173 872 213 984 94");
  context.lineWidth = 9;
  context.strokeStyle = "rgba(91, 147, 136, .35)";
  context.stroke(road);
  context.lineWidth = 1;
  context.strokeStyle = "rgba(127, 163, 153, .8)";
  context.setLineDash([6, 8]);
  context.stroke(road);
  context.setLineDash([]);
}

/** Schematic terrain while the track picker is available. */
export function EmptyWorkspace() {
  return <canvas className={styles.workspace} width={960} height={720} ref={drawBackdrop}
    aria-hidden="true" data-testid="editor-empty-backdrop" />;
}
