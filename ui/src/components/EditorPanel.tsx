import type {Ref} from "react";
import type {EditorLoadStatus, Track} from "../types";
import styles from "./EditorPanel.module.css";
import {TrackPicker} from "./TrackPicker";

/** The Editor tab's sidebar: File with the track to show, what is loading (a line of its own: nothing moves; its bar is a toast) and its Save and Play, the places the 3D view's buttons
    are drawn into (fileRef, toolsRef with the help: there while the page is, hidden with the tab, as the view keeps its state). */
export function EditorPanel({tracks, choice, status, hidden, fileRef, savedRef, toolsRef, onChoose}: {tracks: Track[]; choice: string; status: EditorLoadStatus; hidden: boolean;
                                                                                                      fileRef: Ref<HTMLDivElement>; toolsRef: Ref<HTMLDivElement>;
                                                                                                      savedRef: Ref<HTMLSpanElement>;
                                                                                                      onChoose: (name: string) => void}) {
  return (
    <section id="editor" className="view" hidden={hidden}>
      <div className={styles.scroll}>
        <section className={styles.file}>
          <h3 className={styles.title}>File</h3>
          <TrackPicker tracks={tracks} choice={choice} onChoose={onChoose} />
          <div className={`small muted ${styles.status}`}>
            <span id="edit-status">{status.text}</span>
            <span id="edit-saved" ref={savedRef} />
          </div>
          {tracks.some(t => t.name === choice && !t.build_files && !t.edited) && (
            <p id="edit-note" className="small muted">This track’s build files are gone. The Editor uses the installed track
              and its editing data.</p>
          )}
          <div ref={fileRef} />
        </section>
        <div ref={toolsRef} />
      </div>
    </section>
  );
}
