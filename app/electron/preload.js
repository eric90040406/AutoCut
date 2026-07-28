const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("api", {
  selectClips: () => ipcRenderer.invoke("dialog:selectClips"),
  selectMusic: () => ipcRenderer.invoke("dialog:selectMusic"),
  analyze: (clips, music) => ipcRenderer.invoke("pipeline:analyze", { clips, music }),
  render: (project, grading, subtitles) => ipcRenderer.invoke("pipeline:render", { project, grading, subtitles }),
  getThumbnail: (clipPath, time, grading) => ipcRenderer.invoke("thumbnail:get", { clipPath, time, grading }),
  showItemInFolder: (path) => ipcRenderer.invoke("shell:showItemInFolder", { path }),
  onProgress: (callback) => {
    const listener = (_event, evt) => callback(evt);
    ipcRenderer.on("pipeline:progress", listener);
    return () => ipcRenderer.removeListener("pipeline:progress", listener);
  },
});
