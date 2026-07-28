import React, { useEffect, useState } from "react";

function basename(p) {
  return p.split(/[\\/]/).pop();
}

// Sliders update their own displayed position instantly, but the thumbnail
// regeneration they drive is debounced -- otherwise every drag tick would
// fire an ffmpeg call per visible slot.
function useDebouncedValue(value, delayMs) {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setDebounced(value), delayMs);
    return () => clearTimeout(t);
  }, [value, delayMs]);
  return debounced;
}

function SlotThumbnail({ clipPath, inTime, outTime, grading }) {
  const [src, setSrc] = useState(null);

  useEffect(() => {
    let cancelled = false;
    const midpoint = inTime + (outTime - inTime) / 2;
    window.api.getThumbnail(clipPath, midpoint, grading).then((path) => {
      // Triple slash is the correct form for an absolute Windows path
      // (file:///C:/...) -- file://C:/... is ambiguous (C: reads as a host).
      if (!cancelled) setSrc(`file:///${path.replace(/\\/g, "/")}`);
    });
    return () => {
      cancelled = true;
    };
  }, [clipPath, inTime, outTime, grading.lutIntensity, grading.grain, grading.vignette]);

  if (!src) return <div className="thumb thumb-loading" />;
  return <img className="thumb" src={src} alt="" />;
}

function SlotRow({ index, slot, onCycle, grading }) {
  if (slot.candidates.length === 0) {
    return (
      <div className="slot-row slot-empty">
        <span className="slot-index">#{index + 1}</span>
        <span className="slot-time">
          {slot.slot_start.toFixed(2)}s – {slot.slot_end.toFixed(2)}s
        </span>
        <span className="slot-empty-label">本段沒有合適的素材</span>
      </div>
    );
  }

  const cand = slot.candidates[slot.chosen];
  const n = slot.candidates.length;

  return (
    <div className="slot-row">
      <span className="slot-index">#{index + 1}</span>
      <SlotThumbnail clipPath={cand.clip_path} inTime={cand.in_time} outTime={cand.out_time} grading={grading} />
      <div className="slot-meta">
        <span className="slot-time">
          {slot.slot_start.toFixed(2)}s – {slot.slot_end.toFixed(2)}s
        </span>
        <span className="slot-clip">{basename(cand.clip_path)}</span>
        <span className="slot-score">分數 {cand.score.toFixed(2)}</span>
      </div>
      <div className="slot-controls">
        <button disabled={n < 2} onClick={() => onCycle(index, -1)}>
          ← 上一個候選
        </button>
        <span className="slot-cand-index">
          {slot.chosen + 1}/{n}
        </span>
        <button disabled={n < 2} onClick={() => onCycle(index, 1)}>
          下一個候選 →
        </button>
      </div>
    </div>
  );
}

function GradingSlider({ label, value, onChange }) {
  return (
    <label className="grading-slider">
      <span>{label}</span>
      <input
        type="range"
        min="0"
        max="100"
        value={Math.round(value * 100)}
        onChange={(e) => onChange(Number(e.target.value) / 100)}
      />
      <span className="grading-value">{Math.round(value * 100)}%</span>
    </label>
  );
}

function SubtitleEditor({ subtitles, onChangeSubtitles }) {
  function updateCue(i, patch) {
    onChangeSubtitles(subtitles.map((c, idx) => (idx === i ? { ...c, ...patch } : c)));
  }

  function addCue() {
    const last = subtitles[subtitles.length - 1];
    const start = last ? last.end : 0;
    onChangeSubtitles([...subtitles, { start, end: start + 2, text: "" }]);
  }

  function removeCue(i) {
    onChangeSubtitles(subtitles.filter((_, idx) => idx !== i));
  }

  return (
    <div className="subtitle-editor">
      <h3>字幕</h3>
      {subtitles.map((cue, i) => (
        <div className="subtitle-cue" key={i}>
          <input
            type="number"
            step="0.1"
            value={cue.start}
            onChange={(e) => updateCue(i, { start: Number(e.target.value) })}
            title="開始時間（秒）"
          />
          <span>–</span>
          <input
            type="number"
            step="0.1"
            value={cue.end}
            onChange={(e) => updateCue(i, { end: Number(e.target.value) })}
            title="結束時間（秒）"
          />
          <input
            type="text"
            className="subtitle-text"
            value={cue.text}
            placeholder="字幕文字"
            onChange={(e) => updateCue(i, { text: e.target.value })}
          />
          <button onClick={() => removeCue(i)}>刪除</button>
        </div>
      ))}
      <button onClick={addCue}>+ 新增字幕</button>
    </div>
  );
}

export default function ReviewScreen({
  project,
  beatWarning,
  onChangeProject,
  onRender,
  grading,
  onChangeGrading,
  subtitles,
  onChangeSubtitles,
}) {
  const filled = project.slots.filter((s) => s.candidates.length > 0).length;
  const debouncedGrading = useDebouncedValue(grading, 300);

  function cycle(slotIndex, direction) {
    const slots = project.slots.map((s, i) => {
      if (i !== slotIndex) return s;
      const n = s.candidates.length;
      const chosen = (((s.chosen + direction) % n) + n) % n;
      return { ...s, chosen };
    });
    onChangeProject({ ...project, slots });
  }

  return (
    <div className="screen review-screen">
      <h2>候選片段檢視</h2>
      <p className="review-summary">
        節奏 {project.tempo_bpm.toFixed(1)} BPM ・ {filled}/{project.slots.length} 個卡點已填入
      </p>
      {beatWarning && (
        <div className="warning-banner">
          偵測到的音樂節奏不夠明顯，剪輯結果可能不理想，建議換一首節奏感較強的音樂。
        </div>
      )}

      <div className="grading-panel">
        <GradingSlider
          label="調色強度"
          value={grading.lutIntensity}
          onChange={(v) => onChangeGrading({ ...grading, lutIntensity: v })}
        />
        <GradingSlider
          label="顆粒感"
          value={grading.grain}
          onChange={(v) => onChangeGrading({ ...grading, grain: v })}
        />
        <GradingSlider
          label="暗角"
          value={grading.vignette}
          onChange={(v) => onChangeGrading({ ...grading, vignette: v })}
        />
      </div>

      <div className="slot-list">
        {project.slots.map((slot, i) => (
          <SlotRow key={i} index={i} slot={slot} onCycle={cycle} grading={debouncedGrading} />
        ))}
      </div>

      <SubtitleEditor subtitles={subtitles} onChangeSubtitles={onChangeSubtitles} />

      <div className="review-actions">
        <button className="primary" onClick={onRender}>
          輸出影片
        </button>
      </div>
    </div>
  );
}
