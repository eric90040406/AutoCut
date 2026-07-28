import React, { useState } from "react";
import ImportScreen from "./screens/ImportScreen.jsx";
import ProgressScreen from "./screens/ProgressScreen.jsx";
import ReviewScreen from "./screens/ReviewScreen.jsx";
import DoneScreen from "./screens/DoneScreen.jsx";

// Deliberately a flat, one-way screen sequence (import -> analyze ->
// review -> render -> done): V1 has no project save/resume (Q18), so
// there is nothing to route back to -- starting over just re-mounts App.
export default function App() {
  const [screen, setScreen] = useState("import");
  const [project, setProject] = useState(null);
  const [beatWarning, setBeatWarning] = useState(false);
  const [outputPath, setOutputPath] = useState(null);
  const [error, setError] = useState(null);
  const [grading, setGrading] = useState({ lutIntensity: 1, grain: 1, vignette: 1 });
  const [subtitles, setSubtitles] = useState([]);

  function startOver() {
    setScreen("import");
    setProject(null);
    setBeatWarning(false);
    setOutputPath(null);
    setError(null);
    setGrading({ lutIntensity: 1, grain: 1, vignette: 1 });
    setSubtitles([]);
  }

  return (
    <div className="app">
      <header className="app-header">
        <h1>AI 自動剪輯</h1>
      </header>

      {error && (
        <div className="error-banner">
          發生錯誤：{error}
          <button onClick={startOver}>重新開始</button>
        </div>
      )}

      {screen === "import" && (
        <ImportScreen
          onSubmit={(clips, music) => {
            setError(null);
            setScreen("analyzing");
            window.api
              .analyze(clips, music)
              .then((result) => {
                setBeatWarning(!result.project.beat_confident);
                setProject(result.project);
                setScreen("review");
              })
              .catch((err) => {
                setError(err.message || String(err));
                setScreen("import");
              });
          }}
        />
      )}

      {screen === "analyzing" && <ProgressScreen title="分析素材中" />}

      {screen === "review" && project && (
        <ReviewScreen
          project={project}
          beatWarning={beatWarning}
          onChangeProject={setProject}
          grading={grading}
          onChangeGrading={setGrading}
          subtitles={subtitles}
          onChangeSubtitles={setSubtitles}
          onRender={() => {
            setError(null);
            setScreen("rendering");
            window.api
              .render(project, grading, subtitles)
              .then((result) => {
                setOutputPath(result.output_path);
                setScreen("done");
              })
              .catch((err) => {
                setError(err.message || String(err));
                setScreen("review");
              });
          }}
        />
      )}

      {screen === "rendering" && <ProgressScreen title="輸出影片中" />}

      {screen === "done" && (
        <DoneScreen outputPath={outputPath} onStartOver={startOver} />
      )}
    </div>
  );
}
