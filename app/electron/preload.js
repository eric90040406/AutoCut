const { contextBridge, ipcRenderer, webUtils } = require("electron");

contextBridge.exposeInMainWorld("api", {
  selectClips: () => ipcRenderer.invoke("dialog:selectClips"),
  selectMusic: () => ipcRenderer.invoke("dialog:selectMusic"),
  analyze: (clips, music, mode, shotSeconds) => ipcRenderer.invoke("pipeline:analyze", { clips, music, mode, shotSeconds }),
  render: (project) => ipcRenderer.invoke("pipeline:render", { project }),
  preview: (project) => ipcRenderer.invoke("pipeline:preview", { project }),
  getThumbnail: (clipPath, time) => ipcRenderer.invoke("thumbnail:get", { clipPath, time }),
  saveProject: (project) => ipcRenderer.invoke("project:save", { project }),
  loadProject: () => ipcRenderer.invoke("project:load"),
  clearProject: () => ipcRenderer.invoke("project:clear"),
  saveOutput: (fromPath) => ipcRenderer.invoke("dialog:saveOutput", { fromPath }),
  showItemInFolder: (path) => ipcRenderer.invoke("shell:showItemInFolder", { path }),
  // Drag-and-drop: File objects no longer expose .path in modern Electron.
  pathForFile: (file) => webUtils.getPathForFile(file),
  onProgress: (callback) => {
    const listener = (_event, evt) => callback(evt);
    ipcRenderer.on("pipeline:progress", listener);
    return () => ipcRenderer.removeListener("pipeline:progress", listener);
  },
});
