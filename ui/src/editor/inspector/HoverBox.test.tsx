import {expect, test} from "bun:test";
import {renderToStaticMarkup} from "react-dom/server";
import {HoverBox} from "./HoverBox";
import type {Hovered} from "../types";

const hovered: Hovered = {id: null, kind: "Grass", sort: null, object: "1GRASS_ground_0_0", physics: "Grass", material: "gc_meadow",
  shader: "ksPerPixel", texture: "meadow.dds", textureBytes: 4096, vertices: 900, triangles: 1600, triangle: 12, uv: [0.1, 0.2], shownTo: 3000,
  at: [12.345, 3.2, -40.5], tile: [0, 0], route: null, latLon: null, distance: 80};

const labels = (html: string) => [...html.matchAll(/<dt>([^<]+)<\/dt>/g)].map(m => m[1]);

test("With nothing under the pointer the box keeps its rows, each a dash, so the panel does not jump", () => {
  const empty = renderToStaticMarkup(<HoverBox hovered={null} />), full = renderToStaticMarkup(<HoverBox hovered={hovered} />);
  expect(labels(empty)).toEqual(labels(full));
  expect(empty).toContain("data-empty");
  expect(empty).not.toContain("1GRASS");
  expect(empty).toContain("—");
  expect(full).not.toContain("data-empty");
});

test("A tree under the pointer fills the same rows a meadow has", () => {
  const tree = renderToStaticMarkup(<HoverBox hovered={{...hovered, id: "trees#1", sort: "broadleaf", treefx: {model: "broadleaf", triangles: 100, height: 9, width: 4, foot: [1, 2]}}} />);
  expect(labels(tree)).toEqual(labels(renderToStaticMarkup(<HoverBox hovered={hovered} />)));
  expect(tree).toContain("9.0 m");
});

test("a merged road shows the mapped road ID without claiming it is a deletable object", () => {
  const html = renderToStaticMarkup(<HoverBox hovered={{...hovered, kind: "Road", roadId: "road-a"}} />);
  expect(html).toContain("<dt>ID</dt><dd>road-a</dd>");
});

test("collapsed pointer information shows coordinates and the last route metre", () => {
  const position = {...hovered, route: {metre: 124.8, off: 2.5}};
  const html = renderToStaticMarkup(<HoverBox hovered={null} position={position} positionOnly />);
  expect(labels(html)).toEqual(["AC x, y, z", "Route", "Lat, lon"]);
  expect(html).toContain("<dt>Route</dt><dd>125 m</dd>");
  expect(renderToStaticMarkup(<HoverBox hovered={hovered} positionOnly />)).toContain("<dt>Route</dt><dd>—</dd>");
  expect(html).toContain("12.35, 3.20, -40.50");
  expect(html).not.toContain("Shader"); expect(html).not.toContain("meadow.dds");
});
