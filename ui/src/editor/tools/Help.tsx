import styles from "./Help.module.css";
import {toolDef, toolTitle, type Tool} from "./toolDefs";

/** The active tool's help opens above its toggle in the corner of the view. */
export function Help({tool}: {tool: Tool}) {
  const on = toolDef(tool);
  return (
    <details id="edit-help" className={styles.help}>
      <summary className={styles.helpTitle}>Help</summary>
      <div className={styles.content}>
        {tool === "select" && <>
          <p className="small muted">Choose a tool with its button or the shortcut shown. Shift, Ctrl and Alt change what a click or the wheel does.
            Esc ends a tool · Ctrl+Z undo · Ctrl+S save</p>
          <p className="small muted">Right-click: the menu of what is under it.</p>
          <p className="small muted">View: W A S D · right drag · wheel zooms, held it turns. All keys: Settings → Editor.</p>
        </>}
        <h4 className={styles.helpTool}>{toolTitle(on)}{!on.group && " (Library)"}</h4>
        <p className={styles.about}>{on.about}</p>
        <dl className={styles.keys}>
          {on.help.map(([keys, does]) => <div key={keys}><dt>{keys}</dt><dd>{does}</dd></div>)}
        </dl>
      </div>
    </details>
  );
}
