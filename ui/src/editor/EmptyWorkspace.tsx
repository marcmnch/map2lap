import styles from "./EmptyWorkspace.module.css";

/** A schematic mountain road marks the empty viewport while the track picker is available. */
export function EmptyWorkspace() {
  const road = "M-50 330C85 302 125 202 225 210S413 312 467 252C503 212 407 199 433 161S573 167 597 107S609 24 705-17";
  return <div className={styles.workspace}>
    <svg className={styles.map} viewBox="0 0 640 360" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <g className={styles.contours} fill="none">
        {Array.from({length: 21}, (_, i) => <path key={i} transform={`translate(${i * 3} ${i * 17 - 185})`}
          d="M-120 216C-25 210 14 112 102 121S222 242 333 188S408 82 489 100S621 73 718-8" />)}
      </g>
      <path d={road} className={styles.road} fill="none" strokeWidth="7" />
      <path d={road} className={styles.centreline} fill="none" strokeWidth=".9" strokeDasharray="4 5" />
    </svg>
  </div>;
}
