import {expect, test} from "bun:test";
import {renderToStaticMarkup} from "react-dom/server";
import {SaveDialog} from "./SaveDialog";

test("the Save dialog offers Cancel, Overwrite and Save as new track", () => {
  const html = renderToStaticMarkup(<SaveDialog title="Alpine" taken={[]} canOverwrite
    onOverwrite={() => {}} onSaveNew={() => {}} onCancel={() => {}} />);
  expect([...html.matchAll(/<button[^>]*>([^<]+)<\/button>/g)].map(m => m[1]))
    .toEqual(["Cancel", "Overwrite", "Save as new track"]);
  expect(html).toContain('type="submit">Save as new track');
  expect(html).toContain('type="button">Overwrite');
});
