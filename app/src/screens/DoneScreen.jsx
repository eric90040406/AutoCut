import React from "react";

export default function DoneScreen({ outputPath, onStartOver }) {
  const src = `file:///${outputPath.replace(/\\/g, "/")}`;

  return (
    <div className="screen done-screen">
      <h2>完成</h2>
      <video className="output-player" src={src} controls autoPlay />
      <p className="file-single">{outputPath}</p>
      <div className="review-actions">
        <button className="primary" onClick={() => window.api.showItemInFolder(outputPath)}>
          在資料夾中顯示
        </button>
        <button onClick={onStartOver}>重新開始</button>
      </div>
    </div>
  );
}
