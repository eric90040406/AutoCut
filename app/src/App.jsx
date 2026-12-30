import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";

// AutoCut Studio: one screen, no wizard.
//   left   media bin (drag & drop clips + music)
//   center preview player (rough-cut proxy, regenerated on edit)
//   right  style / aspect / subtitles for the selected moment
//   bottom timeline: waveform + beat markers + slot blocks; click a block,
//          pick a candidate from the filmstrip, preview updates.

const api = typeof window !== "undefined" ? window.api : null;
const DEMO = typeof window !== "undefined" && new URLSearchParams(window.location.search).has("demo");

const STYLES = [
  { id: "natural", label: "自然", filter: (i) => `saturate(${1 + 0.04 * i}) contrast(${1 + 0.02 * i})` },
  { id: "cinema", label: "電影暖色", filter: (i) => `sepia(${0.35 * i}) saturate(${1 + 0.25 * i}) contrast(${1 + 0.08 * i}) hue-rotate(${-8 * i}deg)` },
  { id: "clean", label: "清透", filter: (i) => `saturate(${1 + 0.1 * i}) brightness(${1 + 0.05 * i}) contrast(${1 + 0.03 * i})` },
  { id: "vivid", label: "鮮豔", filter: (i) => `saturate(${1 + 0.55 * i}) contrast(${1 + 0.12 * i})` },
  { id: "mono", label: "黑白", filter: (i) => `grayscale(${i}) contrast(${1 + 0.15 * i})` },
  { id: "original", label: "原片", filter: () => "none" },
];
const ASPECTS = ["16:9", "9:16", "1:1"];
const MODES = [
  { id: "mainstone", label: "Mainstone 自然風", desc: "長鏡頭・硬切・自然聲・少特效" },
  { id: "montage", label: "卡點蒙太奇", desc: "每拍一切・強拍轉場" },
];
const ACTS = [["opening", "開場"], ["main", "主體"], ["closing", "收尾"]];
const DEFAULT_SETTINGS = {
  mode: "mainstone", aspect: "16:9", style: "natural", style_intensity: 1,
  shot_seconds: 4.5, natural_db: -18, music_db: 0, letterbox: true,
  subtitles_enabled: false,
};

function basename(p) { return (p || "").split(/[\\/]/).pop(); }
function fmt(t) {
  if (!isFinite(t)) return "0:00";
  const m = Math.floor(t / 60), s = Math.floor(t % 60);
  return `${m}:${String(s).padStart(2, "0")}`;
}
function fileUrl(p) { return "file:///" + String(p).replace(/\\/g, "/").replace(/^\/+/, ""); }

// Deterministic gradient stand-in when no thumbnail is available (demo mode,
// or before ffmpeg returns) so the layout never collapses.
function gradientFor(seed) {
  let h = 0;
  for (const c of String(seed)) h = (h * 31 + c.charCodeAt(0)) % 360;
  return `linear-gradient(135deg, hsl(${h} 55% 32%), hsl(${(h + 70) % 360} 65% 18%))`;
}

function Thumb({ clipPath, time = 0.5, className = "thumb" }) {
  const [src, setSrc] = useState(null);
  useEffect(() => {
    let alive = true;
    if (api && clipPath && !DEMO) {
      api.getThumbnail(clipPath, time).then((p) => alive && setSrc(fileUrl(p))).catch(() => {});
    }
    return () => { alive = false; };
  }, [clipPath, time]);
  if (src) return <img className={className} src={src} alt="" draggable={false} />;
  return <div className={className} style={{ background: gradientFor(clipPath + time) }} />;
}

function demoProject() {
  const clips = ["surf_waiao_morning.mp4", "jinzun_left.mp4", "drone_coast.mp4", "gopro_barrel.mp4", "sunset_paddle.mp4"];
  const slots = [];
  let t = 0.5;
  for (let i = 0; i < 8; i++) {
    const dur = 4.5;
    slots.push({
      slot_start: t, slot_end: t + dur, chosen: 0, transition_in: null,
      act: i < 2 ? "opening" : i > 5 ? "closing" : "main",
      candidates: clips.map((c, k) => ({
        clip_path: c, in_time: (i * 1.7 + k * 3.1) % 40, out_time: ((i * 1.7 + k * 3.1) % 40) + dur,
        score: 0.92 - k * 0.07,
      })),
    });
    t += dur;
  }
  return {
    version: 2, music_path: "summer_drive.mp3", clip_paths: clips,
    clips: clips.map((path, i) => ({ path, duration: 38 + i * 17 })),
    tempo_bpm: 120, beat_confident: true, duration: t + 0.5,
    beat_times: slots.map((s) => s.slot_start),
    beat_strength: slots.map((_, i) => (i % 4 === 0 ? 0.95 : 0.45)),
    waveform: Array.from({ length: 300 }, (_, i) =>
      Math.min(1, Math.abs(Math.sin(i / 9)) * 0.7 + Math.abs(Math.sin(i / 3.7)) * 0.45)),
    slots,
    settings: { ...DEFAULT_SETTINGS },
    subtitles: [],
  };
}

export default function App() {
  const [clips, setClips] = useState(DEMO ? demoProject().clips : []);
  const [music, setMusic] = useState(DEMO ? "summer_drive.mp3" : null);
  const [project, setProject] = useState(DEMO ? demoProject() : null);
  const [selected, setSelected] = useState(2);
  const [busy, setBusy] = useState(null); // 'analyze' | 'preview' | 'render'
  const [progress, setProgress] = useState("");
  const [error, setError] = useState(null);
  const [previewPath, setPreviewPath] = useState(null);
  const [previewStale, setPreviewStale] = useState(false);
  const [outputPath, setOutputPath] = useState(null);
  const [playhead, setPlayhead] = useState(0);
  const [dragOver, setDragOver] = useState(false);
  const [pendingMode, setPendingMode] = useState("mainstone");
  const [pendingShot, setPendingShot] = useState(4.5);
  const videoRef = useRef(null);
  const saveTimer = useRef(null);

  const settings = { ...DEFAULT_SETTINGS, ...(project?.settings || {}) };
  const duration = project?.duration || project?.slots?.at(-1)?.slot_end || 0;
  const slot = project?.slots?.[selected];
  const styleDef = STYLES.find((s) => s.id === settings.style) || STYLES[0];

  // Restore autosaved project on launch.
  useEffect(() => {
    if (!api || DEMO) return;
    api.loadProject().then((p) => {
      if (p && p.slots) {
        setProject(p);
        setClips(p.clips || (p.clip_paths || []).map((path) => ({ path, duration: null })));
        setMusic(p.music_path);
        setPreviewStale(true);
      }
    }).catch(() => {});
    const off = api.onProgress((evt) => {
      if (evt.event === "progress") setProgress(evt.message || evt.stage || "");
    });
    return off;
  }, []);

  // Autosave every edit (debounced): closing the app loses nothing.
  const updateProject = useCallback((next, { stale = true } = {}) => {
    setProject(next);
    if (stale) setPreviewStale(true);
    if (api && !DEMO) {
      clearTimeout(saveTimer.current);
      saveTimer.current = setTimeout(() => api.saveProject(next).catch(() => {}), 400);
    }
  }, []);

  const patchSettings = (patch) =>
    updateProject({ ...project, settings: { ...settings, ...patch } });

  async function addClips(paths) {
    const fresh = paths.filter((p) => !clips.some((c) => c.path === p));
    setClips([...clips, ...fresh.map((path) => ({ path, duration: null }))]);
  }
  async function pickClips() { if (api) addClips(await api.selectClips()); }
  async function pickMusic() { if (api) { const p = await api.selectMusic(); if (p) setMusic(p); } }

  function onDrop(e) {
    e.preventDefault(); setDragOver(false);
    const files = [...e.dataTransfer.files];
    const paths = files.map((f) => (api ? api.pathForFile(f) : f.name));
    const audio = paths.filter((p) => /\.(mp3|wav|m4a|flac|aac)$/i.test(p));
    const video = paths.filter((p) => /\.(mp4|mov|mkv|avi|webm)$/i.test(p));
    if (video.length) addClips(video);
    if (audio.length) setMusic(audio[0]);
  }

  async function analyze() {
    if (!api || !clips.length || !music) return;
    setBusy("analyze"); setError(null); setProgress("偵測節拍…");
    try {
      const res = await api.analyze(clips.map((c) => c.path), music, pendingMode, pendingShot);
      setProject(res.project);
      setClips(res.project.clips);
      setSelected(0);
      await makePreview(res.project);
    } catch (err) { setError(String(err.message || err)); }
    setBusy(null); setProgress("");
  }

  async function makePreview(proj = project) {
    if (!api || !proj) return;
    setBusy("preview"); setProgress("組裝預覽…");
    try {
      const res = await api.preview(proj);
      setPreviewPath(res.output_path + "?t=" + Date.now());
      setPreviewStale(false);
    } catch (err) { setError(String(err.message || err)); }
    setBusy(null); setProgress("");
  }

  async function render() {
    if (!api || !project) return;
    setBusy("render"); setError(null); setProgress("輸出成品中…");
    try {
      const res = await api.render(project);
      setOutputPath(res.output_path);
      const saved = await api.saveOutput(res.output_path);
      if (saved) setOutputPath(saved);
    } catch (err) { setError(String(err.message || err)); }
    setBusy(null); setProgress("");
  }

  function chooseCandidate(ci) {
    const slots = project.slots.map((s, i) => (i === selected ? { ...s, chosen: ci } : s));
    updateProject({ ...project, slots });
  }

  function switchMode(mode) {
    setPendingMode(mode);
    if (!project) return;
    // Slot structure (long shots vs beat cuts) is built at analyze time;
    // switching mode applies defaults now and rebuilds on re-analyze.
    const defaults = mode === "mainstone"
      ? { style: "natural", natural_db: -18, music_db: 0, letterbox: true, subtitles_enabled: false }
      : { style: "cinema", natural_db: 0, music_db: -15, letterbox: false, subtitles_enabled: true };
    patchSettings({ mode, ...defaults });
  }
  function setAct(act) {
    const slots = project.slots.map((s, i) => (i === selected ? { ...s, act } : s));
    updateProject({ ...project, slots }, { stale: false });
  }
  function moveSlot(dir) {
    const j = selected + dir;
    if (j < 0 || j >= project.slots.length) return;
    const slots = project.slots.map((s) => ({ ...s }));
    // Swap contents, keep timings: order changes, music timeline doesn't.
    const keep = ({ slot_start, slot_end }) => ({ slot_start, slot_end });
    const a = { ...slots[selected], ...keep(slots[j]) };
    const b = { ...slots[j], ...keep(slots[selected]) };
    slots[selected] = b; slots[j] = a;
    updateProject({ ...project, slots });
    setSelected(j);
  }

  function seek(t) {
    setPlayhead(t);
    if (videoRef.current) videoRef.current.currentTime = t;
    const idx = project?.slots.findIndex((s) => t >= s.slot_start && t < s.slot_end);
    if (idx >= 0) setSelected(idx);
  }

  function addSubtitle() {
    const start = Math.round((slot ? slot.slot_start : playhead) * 10) / 10;
    const cues = [...(project.subtitles || []), { start, end: start + 2, text: "" }]
      .sort((a, b) => a.start - b.start);
    updateProject({ ...project, subtitles: cues });
  }

  const activeCue = (project?.subtitles || []).find((c) => playhead >= c.start && playhead < c.end);
  const filled = project ? project.slots.filter((s) => s.candidates.length).length : 0;

  return (
    <div className="studio" onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
         onDragLeave={() => setDragOver(false)} onDrop={onDrop}>
      <header className="topbar">
        <div className="brand">AutoCut <span>自動剪輯工作室</span></div>
        <div className="topbar-actions">
          {project && <span className="meta">{settings.mode === "mainstone" ? "Mainstone 自然風" : "卡點蒙太奇"} ・ {filled}/{project.slots.length} 鏡頭 ・ 已自動存檔</span>}
          <button className="primary" disabled={!clips.length || !music || busy} onClick={analyze}>
            {busy === "analyze" ? "分析中…" : project ? "重新分析" : "開始自動剪輯"}
          </button>
          <button disabled={!project || busy} onClick={() => makePreview()}>
            {busy === "preview" ? "預覽組裝中…" : previewStale ? "更新預覽 ●" : "更新預覽"}
          </button>
          <button className="primary" disabled={!project || busy} onClick={render}>
            {busy === "render" ? "輸出中…" : "輸出成品"}
          </button>
        </div>
      </header>

      {error && <div className="error-banner">發生錯誤：{error}<button onClick={() => setError(null)}>關閉</button></div>}
      {busy && <div className="progress-line"><div className="spinner" />{progress || "處理中…"}</div>}
      {outputPath && !busy && <div className="done-line">成品已輸出：{outputPath}</div>}

      <main className="workspace">
        <aside className={`bin ${dragOver ? "drag-over" : ""}`}>
          <h3>素材</h3>
          <button className="wide" onClick={pickClips}>＋ 加入影片（或拖放進來）</button>
          <div className="clip-list">
            {clips.map((c) => (
              <div className="clip-card" key={c.path}>
                <Thumb clipPath={c.path} time={1} className="clip-thumb" />
                <div className="clip-meta">
                  <span className="clip-name" title={c.path}>{basename(c.path)}</span>
                  <span>{c.duration ? fmt(c.duration) : ""}</span>
                </div>
                <button className="icon" title="移除"
                  onClick={() => setClips(clips.filter((x) => x.path !== c.path))}>✕</button>
              </div>
            ))}
            {!clips.length && <p className="hint">把衝浪/運動素材拖進視窗，<br />再選一首音樂，按「開始自動剪輯」。</p>}
          </div>
          <h3>音樂</h3>
          <button className="wide" onClick={pickMusic}>{music ? "更換音樂" : "＋ 選擇音樂"}</button>
          {music && <p className="music-name" title={music}>♪ {basename(music)}</p>}
          {project && !project.beat_confident && (
            <p className="warn">這首音樂節奏不夠明顯，卡點可能不理想，建議換節奏感強一點的。</p>
          )}
        </aside>

        <section className="stage">
          <div className={`preview-frame aspect-${settings.aspect.replace(":", "-")}`}>
            {previewPath ? (
              <video ref={videoRef} src={fileUrl(previewPath.split("?")[0]) + "?" + previewPath.split("?")[1]}
                controls playsInline
                style={{ filter: styleDef.filter(settings.style_intensity) }}
                onTimeUpdate={(e) => setPlayhead(e.target.currentTime)} />
            ) : slot?.candidates?.length ? (
              <div className="preview-still"
                style={{ background: gradientFor(slot.candidates[slot.chosen].clip_path),
                         filter: styleDef.filter(settings.style_intensity) }}>
                <span>{basename(slot.candidates[slot.chosen].clip_path)}</span>
                <small>{previewStale ? "按「更新預覽」播放粗剪" : "預覽"}</small>
              </div>
            ) : (
              <div className="preview-empty">加入素材與音樂後，<br />這裡會即時播放自動剪好的粗剪</div>
            )}
            {settings.letterbox && <><div className="letterbox-bar top" /><div className="letterbox-bar bottom" /></>}
            {settings.subtitles_enabled && activeCue?.text && <div className="cue-overlay">{activeCue.text}</div>}
          </div>
          <div className="stage-bar">
            <span>{fmt(playhead)} / {fmt(duration)}</span>
            <div className="aspect-switch">
              {ASPECTS.map((a) => (
                <button key={a} className={settings.aspect === a ? "on" : ""}
                  disabled={!project} onClick={() => patchSettings({ aspect: a })}>{a}</button>
              ))}
            </div>
          </div>

          {slot && (
            <div className="candidates">
              <div className="candidates-head">
                鏡頭 #{selected + 1}・{slot.slot_start.toFixed(1)}s–{slot.slot_end.toFixed(1)}s
                {slot.act && <span className="badge">{ACTS.find(([a]) => a === slot.act)?.[1]}</span>}
                {settings.mode === "montage" && slot.transition_in && <span className="badge">強拍轉場</span>}
                <span className="act-switch">
                  {ACTS.map(([a, label]) => (
                    <button key={a} className={slot.act === a ? "on" : ""} onClick={() => setAct(a)}>{label}</button>
                  ))}
                  <button title="往前移" onClick={() => moveSlot(-1)}>←</button>
                  <button title="往後移" onClick={() => moveSlot(1)}>→</button>
                </span>
                <span className="hint">點候選即換片</span>
              </div>
              <div className="filmstrip">
                {slot.candidates.map((cand, ci) => (
                  <button key={ci} className={`cand ${ci === slot.chosen ? "chosen" : ""}`}
                    onClick={() => chooseCandidate(ci)} title={basename(cand.clip_path)}>
                    <Thumb clipPath={cand.clip_path} time={(cand.in_time + cand.out_time) / 2} className="cand-thumb" />
                    <span>{basename(cand.clip_path)}</span>
                  </button>
                ))}
                {!slot.candidates.length && <p className="hint">這段沒有合適素材（素材太短或都被用完了）</p>}
              </div>
            </div>
          )}
        </section>

        <aside className="inspector">
          <h3>剪輯模式</h3>
          <div className="mode-switch">
            {MODES.map((m) => (
              <button key={m.id} className={(project ? settings.mode : pendingMode) === m.id ? "on" : ""}
                onClick={() => switchMode(m.id)}>
                <strong>{m.label}</strong><small>{m.desc}</small>
              </button>
            ))}
          </div>
          {project && settings.analyzed_mode && settings.mode !== settings.analyzed_mode && (
            <p className="warn">模式已切換，按「重新分析」套用新的切點結構。</p>
          )}
          <label className="slider-row">鏡頭長度
            <input type="range" min="3" max="6" step="0.5"
              value={project ? settings.shot_seconds : pendingShot}
              onChange={(e) => { const v = Number(e.target.value); setPendingShot(v);
                if (project) patchSettings({ shot_seconds: v }); }} />
            <span>{(project ? settings.shot_seconds : pendingShot).toFixed(1)}s</span>
          </label>
          <label className="slider-row">自然聲
            <input type="range" min="-36" max="0" step="1" disabled={!project}
              value={settings.natural_db}
              onChange={(e) => patchSettings({ natural_db: Number(e.target.value) })} />
            <span>{settings.natural_db}dB</span>
          </label>
          <label className="slider-row">音樂
            <input type="range" min="-24" max="6" step="1" disabled={!project}
              value={settings.music_db}
              onChange={(e) => patchSettings({ music_db: Number(e.target.value) })} />
            <span>{settings.music_db}dB</span>
          </label>
          <label className="check-row">
            <input type="checkbox" disabled={!project} checked={!!settings.letterbox}
              onChange={(e) => patchSettings({ letterbox: e.target.checked })} />
            電影黑邊（letterbox）
          </label>
          <label className="check-row">
            <input type="checkbox" disabled={!project} checked={!!settings.subtitles_enabled}
              onChange={(e) => patchSettings({ subtitles_enabled: e.target.checked })} />
            顯示字幕
          </label>

          <h3>調色</h3>
          <div className="style-grid">
            {STYLES.map((s) => (
              <button key={s.id} className={settings.style === s.id ? "on" : ""} disabled={!project}
                onClick={() => patchSettings({ style: s.id })}>
                <span className="style-swatch" style={{ background: gradientFor("style" + s.id), filter: s.filter(1) }} />
                {s.label}
              </button>
            ))}
          </div>
          <label className="slider-row">強度
            <input type="range" min="0" max="100" disabled={!project}
              value={Math.round(settings.style_intensity * 100)}
              onChange={(e) => patchSettings({ style_intensity: Number(e.target.value) / 100 })} />
            <span>{Math.round(settings.style_intensity * 100)}%</span>
          </label>

          <h3>字幕</h3>
          <button className="wide" disabled={!project} onClick={addSubtitle}>
            ＋ 在目前鏡頭加字幕
          </button>
          <div className="cue-list">
            {(project?.subtitles || []).map((cue, i) => (
              <div className="cue-row" key={i}>
                <button className="cue-time" onClick={() => seek(cue.start)}>{fmt(cue.start)}</button>
                <input value={cue.text} placeholder="字幕文字"
                  onChange={(e) => {
                    const cues = project.subtitles.map((c, k) => k === i ? { ...c, text: e.target.value } : c);
                    updateProject({ ...project, subtitles: cues });
                  }} />
                <button className="icon" onClick={() =>
                  updateProject({ ...project, subtitles: project.subtitles.filter((_, k) => k !== i) })}>✕</button>
              </div>
            ))}
          </div>
          <p className="hint">專案會自動存檔，關掉重開繼續剪。<br />預覽是低解析粗剪，輸出才是完整畫質。</p>
        </aside>
      </main>

      <footer className="timeline-wrap">
        {project ? (
          <Timeline project={project} duration={duration} selected={selected}
            playhead={playhead} onSelect={(i) => { setSelected(i); seek(project.slots[i].slot_start); }}
            onSeek={seek} />
        ) : (
          <div className="timeline-empty">時間軸會在分析完成後出現：音樂波形、節拍、每個卡點的畫面</div>
        )}
      </footer>
    </div>
  );
}

function Timeline({ project, duration, selected, playhead, onSelect, onSeek }) {
  const ref = useRef(null);
  const wave = project.waveform?.length ? project.waveform : [];
  function clickSeek(e) {
    const rect = ref.current.getBoundingClientRect();
    onSeek(Math.max(0, Math.min(duration, ((e.clientX - rect.left) / rect.width) * duration)));
  }
  return (
    <div className="timeline" ref={ref} onClick={clickSeek}>
      <div className="waveform">
        {wave.map((v, i) => <span key={i} style={{ height: `${Math.max(8, v * 100)}%` }} />)}
      </div>
      <div className="beat-row">
        {(project.beat_times || []).map((t, i) => (
          <span key={i} className={(project.beat_strength?.[i] || 0) > 0.8 ? "beat strong" : "beat"}
            style={{ left: `${(t / duration) * 100}%` }} />
        ))}
      </div>
      <div className="slot-row">
        {project.slots.map((s, i) => {
          const cand = s.candidates[s.chosen];
          return (
            <button key={i}
              className={`slot-block ${i === selected ? "selected" : ""} ${cand ? "" : "empty"}`}
              style={{ left: `${(s.slot_start / duration) * 100}%`,
                       width: `${Math.max(0.8, ((s.slot_end - s.slot_start) / duration) * 100)}%`,
                       background: cand ? gradientFor(cand.clip_path) : undefined }}
              onClick={(e) => { e.stopPropagation(); onSelect(i); }}
              title={`#${i + 1} ${s.slot_start.toFixed(2)}s ${cand ? basename(cand.clip_path) : "無素材"}`}>
              <span>{i + 1}{s.act ? `・${ACTS.find(([a]) => a === s.act)?.[1]}` : ""}</span>
            </button>
          );
        })}
      </div>
      <div className="playhead" style={{ left: `${duration ? (playhead / duration) * 100 : 0}%` }} />
    </div>
  );
}
