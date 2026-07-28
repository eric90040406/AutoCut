import React, { useEffect, useState } from "react";

// Q1's "background queue + progressive display" simplified for V1: this
// is a single linear log of stage events, not per-clip progressive
// unlocking, since there's no editor screen yet for a clip to unlock
// into.
export default function ProgressScreen({ title }) {
  const [events, setEvents] = useState([]);

  useEffect(() => {
    const unsubscribe = window.api.onProgress((evt) => {
      setEvents((prev) => [...prev, evt]);
    });
    return unsubscribe;
  }, []);

  return (
    <div className="screen progress-screen">
      <h2>{title}</h2>
      <div className="spinner" />
      <ul className="log-list">
        {events.map((evt, i) => (
          <li key={i}>{describeEvent(evt)}</li>
        ))}
      </ul>
    </div>
  );
}

function describeEvent(evt) {
  switch (evt.stage) {
    case "beats":
      return "偵測音樂節拍...";
    case "analyze_clip":
      return `分析素材 (${evt.current + 1}/${evt.total})：${evt.message}`;
    case "combine":
      return "整合評分中...";
    case "cutter":
      return "產生剪輯決策中...";
    case "render":
      return "組裝輸出影片中...";
    default:
      return evt.message || evt.event;
  }
}
