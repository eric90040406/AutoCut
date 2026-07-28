import React, { useState } from "react";

export default function ImportScreen({ onSubmit }) {
  const [clips, setClips] = useState([]);
  const [music, setMusic] = useState(null);

  async function pickClips() {
    const paths = await window.api.selectClips();
    if (paths.length) setClips(paths);
  }

  async function pickMusic() {
    const p = await window.api.selectMusic();
    if (p) setMusic(p);
  }

  const canStart = clips.length > 0 && music;

  return (
    <div className="screen import-screen">
      <section>
        <h2>1. 選擇影片素材</h2>
        <button onClick={pickClips}>選擇影片檔案（可多選）</button>
        {clips.length > 0 && (
          <ul className="file-list">
            {clips.map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ul>
        )}
      </section>

      <section>
        <h2>2. 選擇背景音樂</h2>
        <button onClick={pickMusic}>選擇音樂檔案</button>
        {music && <p className="file-single">{music}</p>}
      </section>

      <section>
        <button className="primary" disabled={!canStart} onClick={() => onSubmit(clips, music)}>
          開始分析
        </button>
      </section>
    </div>
  );
}
