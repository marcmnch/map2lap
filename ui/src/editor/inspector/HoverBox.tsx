import type {ReactNode} from "react";
import styles from "./HoverBox.module.css";
import type {Hovered} from "../types";

const fixed = (v: number, digits = 2) => Number(v.toFixed(digits)).toFixed(digits);

function Row({label, children}: {label: string; children: ReactNode}) {
  return <><dt>{label}</dt><dd>{children}</dd></>;
}

const NONE = "—";

/** Pointer details or coordinates and route metre for the collapsed overlay. Empty values keep their rows; technical Inspector details
    use the same full table. A listed id identifies one object inside meshes merged by tile and material. */
export function HoverBox({hovered: h, position = h, id = "hover-box", positionOnly = false}: {
  hovered: Hovered | null; position?: Hovered | null; id?: string; positionOnly?: boolean;
}) {
  const b = h?.treefx;
  const route = position?.route;
  const or = (value: ReactNode | null | undefined | false) => value === null || value === undefined || value === false ? NONE : value;
  return (
    <div id={id} className={styles.box} data-empty={h ? undefined : ""}>
      {!positionOnly && <><h4>{h ? h.kind : NONE}</h4>
      <dl>
        <Row label="ID">{or(h?.id ?? h?.roadId)}</Row>
        <Row label="Type">{or(h?.sort)}</Row>
        <Row label="Height">{or(b && `${fixed(b.height, 1)} m`)}</Row>
        <Row label="Width">{or(b && `${fixed(b.width, 1)} m`)}</Row>
        <Row label="Stands at">{or(b?.foot && `${fixed(b.foot[0], 1)}, ${fixed(b.foot[1], 1)}`)}</Row>
        <Row label="Mesh">{or(h?.object)}</Row>
        <Row label="Physics">{or(h?.physics)}</Row>
        <Row label="Material">{or(h?.material)}</Row>
        <Row label="Shader">{or(h?.shader)}</Row>
        <Row label="Texture">{or(h && <>{h.texture ?? "none"}{h.textureBytes !== null && ` (${Math.ceil(h.textureBytes / 1024)} KB)`}</>)}</Row>
        <Row label="Size">{or(h && `${h.vertices} vertices, ${h.triangles} triangles`)}</Row>
        <Row label="Triangle">{or(h?.triangle)}</Row>
        <Row label="UV">{or(h?.uv && `${fixed(h.uv[0], 3)}, ${fixed(h.uv[1], 3)}`)}</Row>
        <Row label="Shown up to">{or(h && `${Math.round(h.shownTo)} m`)}</Row>
      </dl>
      <h4>Position</h4></>}
      <dl>
        <Row label="AC x, y, z">{or(position && `${fixed(position.at[0])}, ${fixed(position.at[1])}, ${fixed(position.at[2])}`)}</Row>
        {!positionOnly && <Row label="Tile">{or(position && `${position.tile[0]}, ${position.tile[1]}`)}</Row>}
        <Row label="Route">{or(route && <>{Math.round(route.metre)} m{!positionOnly && `, ${fixed(route.off, 1)} m off`}</>)}</Row>
        <Row label="Lat, lon">{or(position?.latLon && `${fixed(position.latLon[0], 6)}, ${fixed(position.latLon[1], 6)}`)}</Row>
        {!positionOnly && <Row label="Camera">{or(h && `${fixed(h.distance, 1)} m away`)}</Row>}
      </dl>
    </div>
  );
}
