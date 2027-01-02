"""Examiner interface. Vanilla JS; no third-party viewer dependency."""
HTML = r'''<!doctype html><html lang="en"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>KinectTrace | Examiner evidence</title>
<style>
:root{color-scheme:dark;font-family:system-ui,Arial,sans-serif;background:#111820;color:#e9f0f5}
*{box-sizing:border-box}body{margin:0}header{background:#192634;padding:14px 20px;border-bottom:1px solid #456}
header strong{font-size:22px}.muted{color:#b3c4d1;font-size:13px}
main{display:grid;grid-template-columns:minmax(0,1.7fr) minmax(320px,1fr);gap:14px;padding:14px;max-width:1900px;margin:auto}
.panel{min-width:0;background:#1c2835;border:1px solid #3b5061;border-radius:9px;padding:12px}
.tabs,.controls,.row{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:10px 0}
button,select,input{font:inherit}button{background:#29435a;color:white;border:1px solid #64849e;border-radius:5px;padding:8px 12px;cursor:pointer;min-height:38px}
button:disabled{opacity:.55;cursor:not-allowed}button.active{background:#426c80;outline:2px solid #9fdee6}
input[type=range]{flex:1;min-width:140px}input[type=number]{width:78px;padding:6px;background:#0d151e;color:white;border:1px solid #64849e}
select{background:#0d151e;color:white;border:1px solid #64849e;padding:6px;max-width:240px}
label{cursor:pointer}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px;line-height:1.4;background:#111b26;padding:10px;border-radius:6px}
h3{margin:15px 0 8px}#rgbstage{position:relative;display:inline-block;max-width:100%;line-height:0}
#rgb{max-width:100%;max-height:66vh;display:block}#overlay{position:absolute;inset:0;width:100%;height:100%;pointer-events:none}
.display{background:#080d12;border:1px solid #425361;min-height:300px;display:flex;align-items:center;justify-content:center;overflow:hidden}
#lightingstage{position:relative;display:inline-block;max-width:100%;line-height:0;touch-action:none}
#lightingimage{max-width:100%;max-height:66vh;display:block}
#lightingoverlay{position:absolute;inset:0;width:100%;height:100%;cursor:crosshair;touch-action:none}
#lightingpanel{display:block;min-height:0;padding:12px}
#lightingworkspace{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:12px;align-items:start;width:100%}
.lightingview{min-width:0;margin:0}.lightingview figcaption{font-weight:600;font-size:14px;margin-bottom:9px;color:#e5f0f5}
#lightingstage{width:100%}#lightingimage{width:100%;height:auto;max-height:none}
#lightingmapstage{position:relative;width:100%;line-height:0}
#lightingmap{width:100%;height:auto;display:block;image-rendering:auto}
#lightingmaproi{position:absolute;inset:0;width:100%;height:100%;pointer-events:none}
#lightinghist{width:100%;height:auto;display:block;background:#101820;border:1px solid #405b6e;border-radius:4px}
.lightinglegend{height:12px;background:linear-gradient(to right,#10102e,#2548a5,#089eac,#80c768,#f2e84b);border-radius:3px;margin-top:10px}
.lightinglegendlabels{display:flex;justify-content:space-between;color:#c1d0dc;font-size:12px;margin-top:4px}
#lightinggraphpanel{margin-top:12px}#lightinggraphpanel h3{font-size:15px;margin:5px 0 8px}
@media(max-width:750px){#lightingworkspace{grid-template-columns:1fr}}
#depthview{image-rendering:pixelated;max-width:100%;max-height:63vh;cursor:crosshair}
#cloudview{width:100%;height:auto;max-height:min(68vh,690px);object-fit:contain;display:block;touch-action:pan-y;cursor:grab}
#cloudpanel{display:block;min-height:0;padding:0;overflow:visible}
#cloudworkspace{display:grid;grid-template-columns:minmax(0,1fr) minmax(275px,340px);gap:12px;align-items:start;width:100%}
#cloudscene{min-width:0}#cloudside{min-width:0;max-height:min(74vh,750px);overflow-y:auto;padding:10px;background:#14212d;border-left:1px solid #3b5061}
#cloudcontrols{display:flex;flex-direction:column;align-items:stretch;gap:9px;margin:0}
#cloudcontrols label{display:flex;flex-direction:column;gap:4px}#cloudcontrols select{max-width:none;width:100%}
#cloudcontrols input[type=number]{width:100%}#cloudcontrols button{width:100%}
#cloudmeasurestatus{font-weight:650;color:#ffdc83;min-height:2em}#cloudmeasurement{white-space:pre-wrap;font-size:14px;line-height:1.5;margin:0;max-height:190px;overflow:auto}
#cloudraw{margin-top:9px}#cloudraw pre{max-height:250px;overflow:auto;font-size:11px}
#cloudzoomcontrols{display:flex;gap:8px}#cloudzoomcontrols button{flex:1}
#cloudpicked{font-size:12px;color:#a9d9e9;overflow-wrap:anywhere}
#cloudview:focus-visible{outline:2px solid #ffdc83}
@media(max-width:920px){#cloudworkspace{grid-template-columns:1fr}#cloudside{max-height:none;overflow:visible;border-left:0;border-top:1px solid #3b5061}}

#cloudview:active{cursor:grabbing}.note{color:#ffd38a;font-size:13px;line-height:1.35}
#message{min-height:1.6em;color:#bbdfef;font-size:14px}#depthpixel{font-weight:600}
[hidden]{display:none!important}a{color:#9bdef6}input:focus-visible,button:focus-visible,select:focus-visible{outline:2px solid #ffda80}
@media(max-width:990px){main{grid-template-columns:1fr}#rgb{max-height:none}}



/* KINECTTRACE_LIGHTING_RIGHT_PANEL_V1 */
/* Photo mode: large evidence, spatial map, all measured results on the right. */
body.kt-photo-mode { --kt-surface:#17212a; --kt-text:#e6edf3; --kt-border:#364754; }
body.kt-photo-mode header { padding:8px 14px; }
body.kt-photo-mode header .muted { display:none; }
body.kt-photo-mode main {
  display:grid; grid-template-columns:minmax(0,1fr) clamp(360px,32vw,560px);
  gap:10px; padding:9px; max-width:none; width:100%; margin:0; align-items:start;
}
body.kt-photo-mode main > .panel { padding:11px; min-width:0; }
body.kt-photo-mode .tabs { gap:6px; margin:2px 0 7px; }
body.kt-photo-mode .tabs button, body.kt-photo-mode #photochooser button,
body.kt-photo-mode #lightingcontrols button { min-height:32px; padding:5px 10px; font-size:13px; }
body.kt-photo-mode #photochooser { margin:3px 0 7px; }
body.kt-photo-mode #lightingcontrols { display:flex; gap:7px; margin:5px 0 7px; align-items:center; flex-wrap:wrap; }
body.kt-photo-mode #lightingcontrols[hidden],body.kt-photo-mode #lightingreport[hidden] { display:none!important; }
body.kt-photo-mode #lightingcontrols > .note { display:none; }
body.kt-photo-mode #lightingpanel { padding:8px; min-height:0; display:block; overflow:visible; }
body.kt-photo-mode #lightingworkspace { display:grid; grid-template-columns:minmax(0,1.1fr) minmax(0,0.9fr); gap:12px; width:100%; align-items:start; }
body.kt-photo-mode .lightingview { min-width:0; margin:0; }
body.kt-photo-mode .lightingview figcaption { color:var(--kt-text); font-size:14px; line-height:1.35; margin:0 0 8px; }
body.kt-photo-mode #lightingstage { width:min(100%,calc(73dvh * var(--kt-photo-ratio,1))); max-width:100%; margin:0 auto; position:relative; }
body.kt-photo-mode #lightingmapstage { width:min(100%,calc(73dvh * var(--kt-map-ratio,1))); max-width:100%; margin:0 auto; position:relative; }
body.kt-photo-mode #lightingimage,body.kt-photo-mode #lightingmap { display:block; width:100%; height:auto; max-width:100%; max-height:none; }
body.kt-photo-mode #lightingoverlay,body.kt-photo-mode #lightingmaproi { position:absolute; inset:0; width:100%; height:100%; }
body.kt-photo-mode .lightinglegend { height:8px; margin-top:7px; }
body.kt-photo-mode .lightinglegendlabels { color:#cad6df; font-size:12px; }
/* The right panel is exclusively measurements, chart and source provenance. */
body.kt-photo-mode #lightingreport { display:flex; flex-direction:column; gap:9px; padding:0; }
body.kt-photo-mode #lightingreport h3 { font-size:15px; margin:3px 0 2px; color:var(--kt-text); }
body.kt-photo-mode #lightingmeasure,body.kt-photo-mode #lightingprovenance {
  background:var(--kt-surface); color:var(--kt-text); border:1px solid var(--kt-border);
  padding:12px; font-size:13px; line-height:1.55; margin:0; white-space:pre-wrap;
  overflow-wrap:anywhere; border-radius:6px;
}
body.kt-photo-mode #lightingmeasure { max-height:33dvh; overflow-y:auto; }
body.kt-photo-mode #lightingprovenance { max-height:17dvh; overflow:auto; font-size:12px; }
body.kt-photo-mode #lightinggraphpanel {
  display:block; margin:6px 0 0; padding:10px 9px; background:var(--kt-surface);
  border:1px solid var(--kt-border); border-radius:7px; min-width:0;
}
body.kt-photo-mode #lightinggraphpanel h3 { margin:0 0 8px; font-size:14px; }
body.kt-photo-mode #lightinggraphpanel .note { display:none; }
body.kt-photo-mode #lightinghist {
  display:block; width:100%; height:235px; max-height:none; border:0; border-radius:3px;
  background:#131c24; image-rendering:auto;
}
body.kt-photo-mode #message { font-size:12px; min-height:0; margin:5px 0; color:#c6d7e2; }
body.kt-photo-mode .kt-no-photo { display:none!important; }
body.kt-photo-mode .panel:first-child > .controls,body.kt-photo-mode #rgbcontrols { display:none!important; }
body.kt-photo-mode #kt-export-report { min-height:32px; padding:5px 10px; }
@media(max-width:1130px){
  body.kt-photo-mode main { grid-template-columns:minmax(0,1fr); }
  body.kt-photo-mode #lightingmeasure { max-height:none; }
  body.kt-photo-mode #lightingprovenance { max-height:none; }
}
@media(max-width:620px){
  body.kt-photo-mode #lightingworkspace { grid-template-columns:minmax(0,1fr); }
  body.kt-photo-mode #lightingstage,body.kt-photo-mode #lightingmapstage { width:min(100%,calc(55dvh * var(--kt-photo-ratio,1))); }
}
/* END_KINECTTRACE_LIGHTING_RIGHT_PANEL_V1 */
/* KINECTTRACE_RIGHT_PANEL_FINISH_V1 */
/* Equal-height side panels; histogram occupies the lower-right area. */
body.kt-photo-mode main {align-items:stretch;}
body.kt-photo-mode main > .panel:nth-of-type(2) {
  display:flex; flex-direction:column; min-height:100%;
}
body.kt-photo-mode #lightingreport {
  display:flex; flex-direction:column; flex:1 1 auto; min-height:0; gap:8px;
}
body.kt-photo-mode #lightingreport > h3:first-child {margin-bottom:1px;}
body.kt-photo-mode #lightinggraphpanel {margin-top:auto;}
body.kt-photo-mode #lightingmeasure,
body.kt-photo-mode #lightingprovenance {font-family:system-ui,sans-serif; color:#dce6ed;}
body.kt-photo-mode #lightingmeasure {display:none;}
body.kt-photo-mode #lightingreport > h3:first-child {display:none;}
body.kt-photo-mode #kt-measures {display:grid;gap:10px;}
body.kt-photo-mode .kt-section-title {font:600 14px/1.4 system-ui,sans-serif;color:#e6edf3;margin:0 0 6px;}
body.kt-photo-mode .kt-measure-card {padding:11px;background:#17212a;border:1px solid #364754;border-radius:7px;}
body.kt-photo-mode .kt-measure-grid {display:grid;grid-template-columns:minmax(0,1fr) auto;gap:6px 12px;align-items:baseline;}
body.kt-photo-mode .kt-measure-label {font:13px/1.4 system-ui,sans-serif;color:#bacad5;}
body.kt-photo-mode .kt-measure-value {font:600 14px/1.4 system-ui,sans-serif;color:#f0f4f7;font-variant-numeric:tabular-nums;text-align:right;}
body.kt-photo-mode .kt-measure-summary {font:12px/1.45 system-ui,sans-serif;color:#c4d2dd;margin:8px 0 0;}
body.kt-photo-mode .kt-region-indicator {color:#FFD43B;}
body.kt-photo-mode #lightingreport details.kt-technical {border:1px solid #364754;border-radius:6px;padding:6px 9px;color:#cad7df;font:12px/1.5 system-ui,sans-serif;}
body.kt-photo-mode #lightingreport details.kt-technical summary {cursor:pointer;}
body.kt-photo-mode #lightingreport details.kt-technical #lightingmeasure {display:block;max-height:25dvh;overflow:auto;margin-top:6px;font:12px/1.5 monospace;white-space:pre-wrap;}
body.kt-photo-mode #lightingprovenance {font:12px/1.5 ui-monospace,monospace;}
body.kt-photo-mode #lightinghist {height:235px;}
body.kt-photo-mode #lightinggraphpanel .note {display:none;}
body.kt-photo-mode #lightinggraphpanel h3 {color:#e6edf3;}
body.kt-photo-mode #lightingcontrols .note {color:#c0ccd6;}
@media(max-width:1130px){
  body.kt-photo-mode main > .panel:nth-of-type(2) {min-height:0;}
  body.kt-photo-mode #lightingreport {flex:initial;}
  body.kt-photo-mode #lightinggraphpanel {margin-top:8px;}
}
/* END_KINECTTRACE_RIGHT_PANEL_FINISH_V1 */

/* KT_PHOTO_COMPACT_RELEASE_V1 */
/* Photo mode owns one viewport; internal panel scroll is a small-screen fallback. */
body.kt-photo-mode {height:100dvh;display:flex;flex-direction:column;overflow:hidden;}
body.kt-photo-mode > header {flex:0 0 auto;}
body.kt-photo-mode main {
  flex:1 1 auto;min-height:0;height:auto;overflow:hidden;
  align-items:stretch;grid-template-columns:minmax(0,1fr) clamp(340px,22vw,400px);
}
body.kt-photo-mode main > .panel {
  box-sizing:border-box;min-height:0;height:100%;max-height:100%;
  overflow-x:hidden;overflow-y:auto;scrollbar-gutter:stable;
}
body.kt-photo-mode main > .panel:first-child {display:flex;flex-direction:column;gap:4px;}
body.kt-photo-mode #photochooser {
  display:flex;flex:0 0 auto;align-items:center;flex-wrap:wrap;
  gap:5px 9px;margin:2px 0 4px;line-height:1.3;
}
/* The same original source name/hash remains in the provenance panel. */
body.kt-photo-mode #photostatus {display:none;}
body.kt-photo-mode #kt-export-report {margin:0;white-space:nowrap;}
body.kt-photo-mode #kt-photo-actions {display:flex;gap:6px;align-items:center;flex-wrap:wrap;}
body.kt-photo-mode #lightingcontrols {
  display:flex;gap:6px;align-items:center;flex-wrap:wrap;
  margin:0;padding:0;min-height:0;
}
body.kt-photo-mode #lightingcontrols[hidden] {display:none!important;}
body.kt-photo-mode #lightingcontrols > .note {display:none;}
body.kt-photo-mode #lightingselection {
  font:500 13px/1.3 system-ui,sans-serif;
  color:#e1e9ef;white-space:nowrap;letter-spacing:0;
}
body.kt-photo-mode #lightingpanel {
  flex:1 1 auto;min-height:0;margin:0;padding:6px;
  overflow:visible;
}
body.kt-photo-mode #lightingworkspace {
  display:grid;grid-template-columns:minmax(0,1.1fr) minmax(0,.9fr);
  gap:12px;align-items:start;margin:0;
}
body.kt-photo-mode .lightingview figcaption {
  font:600 13px/1.3 system-ui,sans-serif;margin:0 0 5px;
}
/* Leave room for toolbar, legend and status without cropping evidence. */
body.kt-photo-mode #lightingstage {
  width:min(100%,calc((100dvh - 200px) * var(--kt-photo-ratio,1)));
  max-width:100%;margin:0 auto;
}
body.kt-photo-mode #lightingmapstage {
  width:min(100%,calc((100dvh - 225px) * var(--kt-map-ratio,1)));
  max-width:100%;margin:0 auto;
}
body.kt-photo-mode #lightingimage,body.kt-photo-mode #lightingmap {
  width:100%;max-width:100%;height:auto;max-height:none;object-fit:contain;
}
body.kt-photo-mode #lightingoverlay,body.kt-photo-mode #lightingmaproi {
  position:absolute;inset:0;width:100%;height:100%;
}
body.kt-photo-mode #message {font:12px/1.25 system-ui,sans-serif;margin:1px 0;min-height:0;}
body.kt-photo-mode #lightingreport {min-height:0;}
body.kt-photo-mode #kt-measures {gap:7px;}
body.kt-photo-mode .kt-measure-card {padding:8px 10px;}
body.kt-photo-mode .kt-measure-grid {gap:4px 10px;}
body.kt-photo-mode .kt-measure-summary {margin:5px 0 0;}
body.kt-photo-mode #lightinggraphpanel {margin-top:7px;padding:7px;}
body.kt-photo-mode #lightinghist {height:200px;}
@media(max-width:1130px){
 body.kt-photo-mode main {grid-template-columns:minmax(0,1fr);}
 body.kt-photo-mode main > .panel {height:auto;max-height:none;overflow:visible;}
 body.kt-photo-mode {height:auto;min-height:100dvh;overflow:auto;display:block;}
 body.kt-photo-mode main {height:auto;overflow:visible;}
}
@media(max-height:620px){
 body.kt-photo-mode #lightingstage {width:min(100%,calc((100dvh - 155px) * var(--kt-photo-ratio,1)));}
 body.kt-photo-mode #lightingmapstage {width:min(100%,calc((100dvh - 175px) * var(--kt-map-ratio,1)));}
}
/* END_KT_PHOTO_COMPACT_RELEASE_V1 */


/* Stable LightingTrace comparison sidebar */
body.kt-photo-mode .kt-comparison {
  width:100%;
  border-collapse:collapse;
  margin-top:10px;
  font-size:13px;
  font-variant-numeric:tabular-nums;
}
body.kt-photo-mode .kt-comparison th,
body.kt-photo-mode .kt-comparison td {
  padding:6px 4px;
  border-bottom:1px solid #364754;
  text-align:right;
}
body.kt-photo-mode .kt-comparison th:first-child {
  text-align:left;
  font-weight:500;
}
body.kt-photo-mode .kt-comparison td:last-child {
  color:#FFD43B;
}
body.kt-photo-mode .kt-region-summary {
  font-size:12px;
  min-height:2.6em;
  margin:8px 0 0;
}
body.kt-photo-mode #kt-measures {flex-shrink:0;}
body.kt-photo-mode #lightinggraphpanel {
  order:1;
  flex-shrink:0;
}
body.kt-photo-mode #lightingreport details {
  order:2;
  flex-shrink:0;
}
body.kt-photo-mode #lightingprovenance {
  max-height:none;
  overflow:visible;
  margin-top:8px;
  user-select:text;
}

</style></head><body><header><strong>KinectTrace / Examiner Evidence Viewer</strong>
<div class="muted">Original RGB · decoded Kinect depth · preserved PLY geometry · 2D pose estimates · source-linked measurements. Examiner controls interpretation.</div></header>
<main><section class="panel">
<div class="tabs" role="group" aria-label="Evidence modality">
<button id="tabrgb" class="active" type="button">RGB + 2D</button>
<button id="tabdepth" type="button">Actual depth</button>
<button id="tabcloud" type="button">3D point cloud</button>
<button id="tablighting" type="button" hidden>LightingTrace</button></div>
<div class="row" id="photochooser" hidden><label>Photo evidence (local JPG / PNG / WebP)
<input id="photofile" type="file" accept="image/jpeg,image/png,image/webp" capture="environment"/></label>
<button id="photoclear" type="button" disabled>Return to Kinect RGB</button>
<span id="photostatus" class="muted">Select a local photograph; no external URL is fetched.</span></div>
<div id="rgbpanel" class="display"><div id="rgbstage"><img id="rgb" alt="Original recorded RGB image"/><canvas id="overlay" aria-label="Estimated pose landmarks overlay"></canvas></div></div>
<div id="lightingpanel" class="display" hidden>
<div id="lightingworkspace">
<figure class="lightingview"><figcaption>Original RGB evidence · select region</figcaption><div id="lightingstage"><img id="lightingimage" alt="Original preserved RGB evidence for lighting inspection"/><canvas id="lightingoverlay" aria-label="Drag to select a rectangular RGB lighting region"></canvas></div></figure>
<figure class="lightingview"><figcaption>Spatial brightness · fixed 0–255 luma</figcaption><div id="lightingmapstage"><canvas id="lightingmap" width="1920" height="1080" aria-label="Measured spatial RGB luma map"></canvas><canvas id="lightingmaproi" width="1920" height="1080" aria-label="ROI location on derived brightness map"></canvas></div><div class="lightinglegend"></div><div class="lightinglegendlabels"><span>0 · dark</span><span>128</span><span>255 · bright</span></div></figure>
</div>
<div id="lightinggraphpanel"><h3 id="lightinghisttitle">Luma histogram · full RGB frame</h3><canvas id="lightinghist" width="1000" height="260" aria-label="Luminance histogram of the whole RGB frame or selected region"></canvas><p class="note">Histogram counts are normalized to pixel share for meaningful full-frame versus ROI comparison. Spatial map always uses the original full-frame RGB evidence.</p></div>
</div>
<div id="depthpanel" class="display" hidden><img id="depthview" alt="Visual contrast rendering of decoded original depth in mm"/></div>
<div id="cloudpanel" class="display" hidden><div id="cloudworkspace"><div id="cloudscene"><canvas id="cloudview" tabindex="0" width="900" height="560" aria-label="3D point-cloud preview. Click a displayed point to select its original PLY vertex; drag to rotate."></canvas><p class="note" style="margin:7px 10px">Click a visible point to measure. Drag to rotate. Scroll normally; use +/− to zoom.</p></div><aside id="cloudside" aria-label="3D measurement controls and results"></aside></div></div>
<p id="message" role="status" aria-live="polite"></p>
<div id="depthcontrols" hidden><button id="depthload" type="button">Load actual depth from native recording</button>
<span id="depthpixel">Choose a pixel to inspect exact depth (mm).</span>
<p class="note" id="depthlegend">Depth preview contrast is scaled per frame; invalid pixels are black. Exact millimeters come from the original replayed Float samples.</p></div>
<div id="lightingcontrols" hidden><p class="note">Original RGB pixels are unchanged. Drag on the image to select a region; click Clear selection for the whole field. All coordinates refer to the original RGB image.</p>
<button id="lightingclear" type="button">Clear selection</button><button id="lightingreload" type="button">Refresh lighting measurements</button><span id="lightingselection"></span>
<p class="note">The spatial map uses 64-pixel tile means, fixed 0–255 encoded RGB luma; it is not lux. Surface reflectance and camera processing contribute to brightness.</p></div>
<div id="cloudcontrols" hidden><strong>3D measurements</strong><span>PLY frames: </span><select id="cloudframes" aria-label="Select exact saved PLY pair"></select>
<button type="button" id="cloudjump">Jump to saved PLY</button>
<button type="button" id="cloudreset">Reset 3D view</button><div id="cloudzoomcontrols"><button type="button" id="cloudzoomin" aria-label="Zoom into 3D cloud">Zoom +</button><button type="button" id="cloudzoomout" aria-label="Zoom out of 3D cloud">Zoom −</button></div>
<label>Measurement <select id="cloudtool" aria-label="Geometry measurement instrument"><option value="inspect">Inspect</option><option value="distance">Distance (2 clicks)</option><option value="plane">Plane (click center)</option><option value="surface">Surface (click center)</option></select></label>
<label>Neighborhood radius (m) <input id="cloudradius" type="number" min="0.001" step="0.01" value="0.15" aria-label="3D neighborhood radius in meters"/></label>
<div id="cloudmeasurestatus" role="status" aria-live="polite">Inspect mode · click a point</div>
<button type="button" id="cloudclear">Clear selection</button><span id="cloudpicked"></span>
<div id="cloudmeasurement" aria-live="polite">Select Distance, Plane, or Surface to begin.</div>
<details id="cloudraw"><summary>Full measurement JSON and provenance</summary><pre id="cloudjson">No measurement yet.</pre></details>
<p class="note">Drag to rotate, click to select a measured 3D point; use Zoom buttons to magnify. Mouse-wheel scrolls the page normally. Preview is deterministically subsampled from the exact saved PLY; all source geometry stays unchanged.</p></div>
<div class="controls"><button type="button" id="prev">◀ Previous</button><input id="slider" type="range" min="0" max="0" value="0" aria-label="Frame pair index"/>
<button id="next" type="button">Next ▶</button><label>Pair <input id="index" type="number" min="0" value="0"/></label></div>
<div class="row" id="rgbcontrols"><label><input id="left" type="checkbox" checked/> Left landmarks</label>
<label><input id="right" type="checkbox" checked/> Right landmarks</label>
<label><input id="lines" type="checkbox" checked/> Estimated limb lines</label></div>
<p id="summary"></p><p class="note">2D circles are stored RGB pose estimates; XYZ values are measured visible depth-surface samples, not verified internal joint centers. RGB, depth, and PLY are different representations with separate provenance.</p>
</section><section class="panel"><h3>Frame metadata & measurements</h3><pre id="metadata">Loading…</pre>
<h3>Landmark samples</h3><pre id="joints"></pre><h3>Source provenance</h3><pre id="source"></pre>
<h3>Selected geometry provenance</h3><pre id="modsource">Choose a modality.</pre>
<section id="lightingreport" hidden><h3>LightingTrace measurements</h3><pre id="lightingmeasure">Select LightingTrace to analyze this exact preserved RGB frame.</pre><h3>Exact-frame provenance</h3><pre id="lightingprovenance"></pre></section>
<section id="diagnosticpanel" hidden><h3>KinectTrace forensic findings</h3>
<pre id="diagnosticsummary"></pre><label>Native parser report <select id="diagnosticevents"></select></label>
<button type="button" id="diagnosticline">Inspect original log line</button>
<pre id="diagnosticsource">Select a parser report for source evidence.</pre>
<details><summary>Exact depth sequence gaps</summary><pre id="diagnosticgaps"></pre></details>
<details><summary>Unreconciled sequence ranges</summary><pre id="diagnosticboundaries"></pre></details>
<p class="note">Diagnostic log sequences are not automatically mapped to displayed RGB/depth pairs or PLY geometry without verified correspondence.</p>
</section></section></main>
<script>
(()=>{'use strict';
const $=x=>document.getElementById(x);let state=null,current=0,token=0,mode='rgb',manifest=null;
let lightingROI=null,lightingDrag=null,lightingSeq=0,lastLightingSpatial=null;
let photoActive=false,photoSelection=0;
let cloud=null,rotationX=-.1,rotationY=.1,zoom=1,drag=null,lastCloudPoints=[],paintTicket=0;
let cloudSelection=[],cloudMeasureSeq=0;
$('cloudside').appendChild($('cloudcontrols')); // Controls stay beside 3D evidence, not below it.

const parts=['hip','knee','ankle'];
const fmt=(v,d=4)=>v===null||v===undefined||v===''?'—':Number.isFinite(Number(v))?Number(v).toFixed(d):String(v);
const safe=(s)=>s===null||s===undefined?'—':String(s);
function notice(msg){$('message').textContent=msg;}
function paintPose(){if(!state||!$('rgb').naturalWidth)return;const cn=$('overlay'),im=$('rgb');cn.width=im.naturalWidth;cn.height=im.naturalHeight;
 const c=cn.getContext('2d');c.clearRect(0,0,cn.width,cn.height);
 for(const side of ['left','right']){if(!$(side).checked)continue;const pts=state.markers_rgb_px[side],arr=[];
 for(const part of parts){const p=pts[part];if(!p||p[0]===null||p[1]===null)continue;arr.push(p);
 c.beginPath();c.arc(p[0],p[1],9,0,Math.PI*2);c.strokeStyle=side==='left'?'#00e6e6':'#ffbf42';c.lineWidth=4;c.stroke();
 c.font='bold 22px sans-serif';c.fillStyle=c.strokeStyle;c.fillText(side[0].toUpperCase()+'-'+part,p[0]+12,p[1]-12);}
 if($('lines').checked&&arr.length===3){c.beginPath();c.moveTo(arr[0][0],arr[0][1]);for(const p of arr.slice(1))c.lineTo(p[0],p[1]);c.strokeStyle=side==='left'?'#00e6e6':'#ffbf42';c.lineWidth=3;c.stroke();}}
}
function useTab(next){mode=next;for(const v of ['rgb','depth','cloud','lighting']){
 $('tab'+v).classList.toggle('active',v===next);$(''+v+'panel').hidden=v!==next;}
 $('rgbcontrols').hidden=next!=='rgb';$('depthcontrols').hidden=next!=='depth';$('cloudcontrols').hidden=next!=='cloud';$('lightingcontrols').hidden=next!=='lighting';$('lightingreport').hidden=next!=='lighting';
 notice('');if(next==='depth')loadDepth(current);else if(next==='cloud')loadCloud(current);else if(next==='lighting'){showLightingImage();loadLighting();}else paintPose();}
async function json(url,opts){const response=await fetch(url,opts);if(!response.ok)throw Error(`${response.status} ${await response.text()}`);return response.json();}
async function show(i){const gen=++token;const max=Number($('slider').max)||0;i=Math.max(0,Math.min(max,Math.trunc(Number(i)||0)));
 try{const data=await json('/api/frame?i='+i);if(gen!==token)return;current=i;state=data;
 $('slider').max=data.total_pairs-1;$('slider').value=i;$('index').max=data.total_pairs-1;$('index').value=i;
 const im=new Image();im.onload=()=>{if(gen!==token)return;$('rgb').src=im.src;paintPose();};im.onerror=()=>notice('Original RGB unavailable.');im.src='/rgb?i='+i;
 $('summary').textContent=`Pair ${i} / ${data.total_pairs-1} · RGB seq ${data.color_sequence} · RGB index ${data.color_index} · depth index ${data.depth_index}`;
 const v=data.v2;
 $('metadata').textContent=`Color timestamp ticks: ${safe(data.color_timestamp_ticks)}\nDepth timestamp ticks: ${safe(data.depth_timestamp_ticks)}\nRGB↔depth pairing delta: ${fmt(data.pairing_delta_ms)} ms\nDetected persons: ${safe(data.pose_people)}\nExact-pair saved PLY: ${data.point_cloud_available?'yes':'no'}\n\nV2 ${v?'preserved measurements':'not provided'}\n`+(v?Object.entries(v).map(([k,x])=>`${k}: ${safe(x)}`).join('\n'):'');
 $('joints').textContent=['left','right'].map(side=>side.toUpperCase()+'\n'+parts.map(part=>{
 const k=data.markers_rgb_px[side][part],j=data.sampled_xyz[side][part];
 return part+'\n RGB estimate: '+(k?`(${fmt(k[0],1)}, ${fmt(k[1],1)}) px; confidence ${fmt(k[2],3)}`:'unavailable')+
 '\n depth XYZ sample: '+(j?`(${j.xyz_depth_m.map(x=>fmt(x)).join(', ')}) m; match ${fmt(j.rgb_depth_match_distance_px)} px; recorded_valid=${j.valid}`:'unavailable');}).join('\n')).join('\n\n');
 $('source').textContent=JSON.stringify(data.provenance,null,2);
 if(mode==='depth')loadDepth(i);else if(mode==='cloud')loadCloud(i);else if(mode==='lighting'){lightingROI=null;lastLightingSpatial=null;showLightingImage();loadLighting();}else{$('modsource').textContent='Original recorded RGB: '+data.provenance.source_image;notice('');}
 }catch(e){notice('Frame error: '+e.message);}}
async function loadDepth(i){const gen=token;try{const d=await json('/api/depth/status?i='+i);if(gen!==token||mode!=='depth')return;
 $('depthload').disabled=!d.can_export||d.available;
 $('depthload').textContent=d.available?'Decoded depth cached':d.can_export?'Load actual depth from native recording':'Native replay helper not configured';
 $('modsource').textContent=JSON.stringify(d,null,2);
 if(!d.available){$('depthview').removeAttribute('src');notice('Depth for this exact frame is not exported. No substitute or inferred image shown.');return;}
 const image=new Image();image.onload=()=>{if(gen!==token)return;$('depthview').src=image.src;notice('Decoded Kinect Float depth (mm), exact pair '+i+'. Click a pixel to read mm.');};
 image.onerror=()=>notice('Depth preview unavailable; raw depth cache remains preserved.');image.src='/depth/preview?i='+i;
 }catch(e){notice('Depth error: '+e.message);}}
async function loadCloud(i){const gen=token;cloud=null;cloudSelection=[];cloudMeasureSeq++;$('cloudmeasurement').textContent='Select Distance, Plane, or Surface to begin.';$('cloudjson').textContent='No measurement yet.';cloudStatus();paintCloud();
 try{if(!state?.point_cloud_available){$('modsource').textContent='No preserved PLY for exact pair '+i+'. Choose a saved PLY pair in the dropdown.';notice('No exact-frame PLY. The viewer will not substitute a different frame.');return;}
 const p=await json('/api/cloud?i='+i);if(gen!==token||mode!=='cloud')return;cloud=p;
 $('modsource').textContent=JSON.stringify({source_file:p.source_file,sha256:p.sha256,format:p.format,valid_vertices:p.valid_positive_z_vertices,total_vertices:p.total_vertices,preview_vertices:p.preview_vertices,preview_stride:p.preview_stride,bounds_xyz_m:p.bounds_xyz_m,coordinate_frame:p.coordinate_frame},null,2);
 notice('Preserved PLY pair '+i+' · '+p.preview_vertices+' preview points of '+p.total_vertices+' original vertices.');paintCloud();
 }catch(e){notice('PLY error: '+e.message);}}
function resetCloud(){rotationX=-.1;rotationY=.1;zoom=1;paintCloud();}
// Screen-only projection. Native XYZ and interactive rotation remain unchanged.
function projectCloudToCanvas(x,y,width,height,scale){return [width/2+x*scale,height/2+y*scale];}
function paintCloud(){cancelAnimationFrame(paintTicket);paintTicket=requestAnimationFrame(()=>{
 const cn=$('cloudview'),ctx=cn.getContext('2d'),w=cn.width,h=cn.height;ctx.fillStyle='#0a1119';ctx.fillRect(0,0,w,h);lastCloudPoints=[];
 if(!cloud?.xyz_m?.length){ctx.fillStyle='#cedce5';ctx.font='20px sans-serif';ctx.fillText('No exact-pair PLY points loaded',24,45);return;}
 const bounds=cloud.bounds_xyz_m,center=bounds.map(b=>(b[0]+b[1])/2);
 const extent=Math.max(...bounds.map(b=>b[1]-b[0]),.01),scale=Math.min(w,h)*.72/extent*zoom;
 const cy=Math.cos(rotationY),sy=Math.sin(rotationY),cx=Math.cos(rotationX),sx=Math.sin(rotationX);
 for(let i=0;i<cloud.xyz_m.length;i++){const p=cloud.xyz_m[i],x=p[0]-center[0],y=p[1]-center[1],z=p[2]-center[2];
 const xx=x*cy+z*sy,zz=-x*sy+z*cy,yy=y*cx-zz*sx;
 // Kinect depth-camera +Y points downward; canvas +Y also points downward.
 // This display transform does not change saved or selected native XYZ values.
 const [px,py]=projectCloudToCanvas(xx,yy,w,h,scale);
 lastCloudPoints.push([px,py,i]);if(px<0||px>=w||py<0||py>=h)continue;
 const rgb=cloud.rgb?.[i];ctx.fillStyle=rgb?`rgb(${rgb[0]},${rgb[1]},${rgb[2]})`:'#94d8e7';ctx.fillRect(px,py,2.2,2.2);}
 // Selected points are drawn over the original renderer, using preview-to-source mapping.
 const pins=cloudSelection.map(idx=>lastCloudPoints.find(p=>p[2]*cloud.preview_stride===idx)).filter(Boolean);
 if(pins.length===2){ctx.beginPath();ctx.moveTo(pins[0][0],pins[0][1]);ctx.lineTo(pins[1][0],pins[1][1]);ctx.strokeStyle='#ffe06d';ctx.lineWidth=3;ctx.stroke();}
 pins.forEach(([px,py],i)=>{ctx.beginPath();ctx.arc(px,py,9,0,Math.PI*2);ctx.strokeStyle=i===0?'#ffd166':'#52e7f0';ctx.lineWidth=3;ctx.stroke();ctx.fillStyle=ctx.strokeStyle;ctx.font='bold 16px sans-serif';ctx.fillText(i===0?'A':'B',px+11,py-10);});
 ctx.font='15px sans-serif';ctx.fillStyle='#c9dbe5';ctx.fillText('PLY native XYZ (m) · drag rotate · click to select',12,24);
 });}
function showLightingImage(){if(!photoActive && !manifest.total_pairs)return;
 const im=$('lightingimage'),i=current;im.onload=()=>{if(current!==i)return;$('lightingstage').style.setProperty('--kt-photo-ratio',String(im.naturalWidth/im.naturalHeight));const c=$('lightingoverlay');c.width=im.naturalWidth;c.height=im.naturalHeight;paintLightingROI();};
 im.onerror=()=>notice('RGB evidence unavailable for LightingTrace');im.src=photoActive?'/photo/image?v='+photoSelection:'/rgb?i='+i;
}
function paintLightingROI(){const c=$('lightingoverlay'),ctx=c.getContext('2d');ctx.clearRect(0,0,c.width,c.height);
 if(!lightingROI){paintLightingMapSelection();return;}const [x,y,w,h]=lightingROI;ctx.strokeStyle='#FFD43B';ctx.lineWidth=Math.max(2,c.width/750);ctx.strokeRect(x,y,w,h);
 ctx.fillStyle='rgba(255,204,85,.14)';ctx.fillRect(x,y,w,h);paintLightingMapSelection();
}
function lightingPoint(e){const c=$('lightingoverlay'),r=c.getBoundingClientRect();return [
 Math.max(0,Math.min(c.width,Math.round((e.clientX-r.left)/r.width*c.width))),
 Math.max(0,Math.min(c.height,Math.round((e.clientY-r.top)/r.height*c.height)))];}
$('lightingoverlay').addEventListener('pointerdown',e=>{if(mode!=='lighting')return;const p=lightingPoint(e);lightingDrag={id:e.pointerId,start:p};$('lightingoverlay').setPointerCapture(e.pointerId);});
$('lightingoverlay').addEventListener('pointermove',e=>{if(!lightingDrag||e.pointerId!==lightingDrag.id)return;
 const a=lightingDrag.start,b=lightingPoint(e);const x=Math.min(a[0],b[0]),y=Math.min(a[1],b[1]);
 lightingROI=[x,y,Math.max(1,Math.abs(a[0]-b[0])),Math.max(1,Math.abs(a[1]-b[1]))];
 if(x+lightingROI[2]>$('lightingoverlay').width)lightingROI[2]=$('lightingoverlay').width-x;
 if(y+lightingROI[3]>$('lightingoverlay').height)lightingROI[3]=$('lightingoverlay').height-y;
 paintLightingROI();});
$('lightingoverlay').addEventListener('pointerup',e=>{if(!lightingDrag||e.pointerId!==lightingDrag.id)return;
 lightingDrag=null;if(lightingROI)loadLighting();});
$('lightingclear').addEventListener('click',()=>{lightingROI=null;paintLightingROI();loadLighting();});
$('lightingreload').addEventListener('click',loadLighting);
$('photofile').addEventListener('change',async e=>{
 const f=e.target.files?.[0];if(!f)return;
 const serial=++photoSelection;
 if(f.size>16*1024*1024){notice('Photo exceeds 16 MiB limit');return;}
 $('photostatus').textContent='Reading selected photo…';
 try{
   const response=await fetch('/api/photo/select',{method:'POST',headers:{'Content-Type':f.type},body:f});
   if(!response.ok)throw Error(`${response.status} ${await response.text()}`);
   const data=await response.json();if(serial!==photoSelection)return;
   photoActive=true;lightingROI=null;lastLightingSpatial=null;
   $('photoclear').disabled=false;
   $('photostatus').textContent=f.name+' · SHA-256 '+data.sha256.slice(0,16)+'…';
   useTab('lighting');
 }catch(err){notice('Photo selection failed: '+err.message);$('photostatus').textContent='Photo not selected';}
});
$('photoclear').addEventListener('click',()=>{
 photoActive=false;photoSelection++;lightingROI=null;lastLightingSpatial=null;
 $('photofile').value='';$('photoclear').disabled=true;
 $('photostatus').textContent='Kinect RGB mode';
 if(manifest.total_pairs){useTab('lighting');} else {notice('Choose another photograph');}
});
function lightingColor(v){
 const points=[[16,16,46],[37,72,165],[8,158,172],[128,199,104],[242,232,75]];
 const q=Math.max(0,Math.min(255,v))/255*4,lo=Math.min(3,Math.floor(q)),a=q-lo;
 return points[lo].map((x,i)=>Math.round(x+(points[lo+1][i]-x)*a));
}
function paintLightingMapSelection(){
 const c=$('lightingmaproi'),ctx=c.getContext('2d');ctx.clearRect(0,0,c.width,c.height);
 if(!lightingROI)return;const [x,y,w,h]=lightingROI;
 ctx.lineWidth=Math.max(3,c.width/500);ctx.strokeStyle='#FFD43B';ctx.setLineDash([18,10]);
 ctx.strokeRect(x,y,w,h);ctx.setLineDash([]);ctx.fillStyle='rgba(255,209,76,.12)';ctx.fillRect(x,y,w,h);
}
function paintLightingMap(spatial){
 lastLightingSpatial=spatial;const c=$('lightingmap'),ctx=c.getContext('2d');
 const sourceWidth=Math.max(...spatial.tiles.map(t=>t.xywh[0]+t.xywh[2]));
 const sourceHeight=Math.max(...spatial.tiles.map(t=>t.xywh[1]+t.xywh[3]));
 $('lightingmapstage').style.setProperty('--kt-map-ratio',String(sourceWidth/sourceHeight));
 c.width=sourceWidth;c.height=sourceHeight;
 const over=$('lightingmaproi');over.width=sourceWidth;over.height=sourceHeight;
 ctx.clearRect(0,0,c.width,c.height);
 for(const t of spatial.tiles){const [x,y,w,h]=t.xywh;const rgb=lightingColor(t.mean);
 ctx.fillStyle=`rgb(${rgb.join(',')})`;ctx.fillRect(x,y,w,h);}
 paintLightingMapSelection();
}
function paintLightingHist(counts,whole,selected){
 const canvas=$('lightinghist'),ctx=canvas.getContext('2d');
 const width=Math.max(320,Math.round(canvas.getBoundingClientRect().width||420));
 const height=235,dpr=Math.min(window.devicePixelRatio||1,2);
 canvas.width=Math.round(width*dpr);canvas.height=Math.round(height*dpr);
 ctx.setTransform(dpr,0,0,dpr,0,0);
 ctx.clearRect(0,0,width,height);
 const left=47,right=10,top=30,bottom=37,gw=width-left-right,gh=height-top-bottom;
 const sum=a=>a.reduce((n,v)=>n+v,0)||1;
 const fullTotal=sum(whole),roiTotal=sum(counts);
 const shares=whole.map(v=>v/fullTotal);
 const roiShares=counts.map(v=>v/roiTotal);
 const maxShare=Math.max(0.000001,...shares,...(selected?roiShares:[]));
 ctx.fillStyle='#131c24';ctx.fillRect(0,0,width,height);
 ctx.strokeStyle='#364754';ctx.lineWidth=1;
 for(let i=0;i<=4;i++){
   const y=top+gh*(1-i/4);
   ctx.beginPath();ctx.moveTo(left,y+.5);ctx.lineTo(width-right,y+.5);ctx.stroke();
   ctx.textAlign='right';ctx.font='12px system-ui';ctx.fillStyle='#cbd5df';
   ctx.fillText((maxShare*100*i/4).toFixed(1)+'%',left-6,y+4);
 }
 const barWidth=gw/256;
 function bars(values,fill){
   ctx.fillStyle=fill;
   for(let i=0;i<256;i++){
     const h=values[i]/maxShare*gh;
     if(h>0)ctx.fillRect(left+i*barWidth,top+gh-h,Math.max(barWidth,0.7),h);
   }
 }
 bars(shares,'#8bacc4');
 if(selected)bars(roiShares,'rgba(255,212,59,0.88)');
 ctx.font='12px system-ui';ctx.fillStyle='#dbe5eb';ctx.textAlign='center';
 for(const v of [0,64,128,192,255]){
   const x=left+v*gw/255;ctx.fillText(String(v),x,height-16);
 }
 ctx.textAlign='center';ctx.fillText('Encoded luminance (0–255)',left+gw/2,height-2);
 ctx.textAlign='left';ctx.font='12px system-ui';
 ctx.fillStyle='#8bacc4';ctx.fillRect(left,8,11,11);
 ctx.fillStyle='#e4eaf0';ctx.fillText('Full image',left+16,18);
 if(selected){ctx.fillStyle='#FFD43B';ctx.fillRect(left+115,8,11,11);ctx.fillStyle='#e4eaf0';ctx.fillText('Selected region',left+130,18);}
}
async function loadLighting(){if(mode!=='lighting'||!manifest?.lightingtrace_available)return;if(!photoActive && !manifest.total_pairs){$('lightingmeasure').textContent='Choose a photograph to begin.';return;}const gen=++lightingSeq,i=current,selectedPhoto=photoSelection,fromPhoto=photoActive;
 let url=photoActive?'/api/photo/lighting':'/api/lighting?i='+i;if(lightingROI){const [x,y,w,h]=lightingROI;url+=`${url.includes("?")?"&":"?"}x=${x}&y=${y}&w=${w}&h=${h}`;}
 try{const d=await json(url);if(gen!==lightingSeq||i!==current||mode!=='lighting'||selectedPhoto!==photoSelection||fromPhoto!==photoActive)return;
 window.ktLastLightingReport=d;
 const region=d.regions.examiner_selection||null;const a=region||d.whole_image;
 $('lightingselection').textContent=region?'Region '+JSON.stringify(region.xywh):'Whole RGB frame';
  $('lightingmeasure').textContent=`Assessment: ${d.evaluation.verdict}

IMAGE MEASUREMENTS

RGB image dimensions: ${d.dimensions_wh.join(' × ')} px
Pixels examined: ${a.pixels.toLocaleString()}
Mean luma: ${a.luma_mean.toFixed(2)}
Median luma: ${a.luma_median.toFixed(2)}
Pixels with any channel at 255: ${a.any_channel_255_pixels.toLocaleString()} (${(a.any_channel_255_fraction*100).toFixed(3)}%)
Pixels with any channel at 0: ${a.any_channel_zero_pixels.toLocaleString()} (${(a.any_channel_zero_fraction*100).toFixed(3)}%)
Pixels with all channels at 255: ${a.all_channels_255_pixels}
Pixels with all channels at 0: ${a.all_channels_zero_pixels}
Luma percentiles (P01 / P99): ${Number(a.luma_percentiles['1']).toFixed(2)} / ${Number(a.luma_percentiles['99']).toFixed(2)}

All luma measurements use the encoded intensity range of 0–255.

DIAGNOSTIC FINDING

The analysis characterizes the intensity distribution and channel saturation of the examined image region.

MEASUREMENT LIMITATIONS

LightingTrace analyzes recorded RGB pixel intensities, which are influenced by illumination, surface reflectance, and camera response. It does not measure physical illuminance (lux), identify light sources, or diagnose hardware defects from pixel saturation alone. Temporal flicker analysis requires multiple frames.`;
 $('lightingprovenance').textContent=photoActive?`SOURCE: Local photo selected by examiner\nSHA-256: ${d.source.sha256}\nSOURCE: ${d.source.path}\nNo Kinect capture metadata or depth assumed.`:`SOURCE SHA-256: ${d.source.sha256}\nEXACT PAIR: ${d.pair_index}\nCOLOR INDEX: ${d.color_index}\nDEVICE TICKS: ${d.color_timestamp_ticks}\nSOURCE: ${d.source.path}`;
 paintLightingMap(d.spatial);paintLightingHist(a.luma_histogram_256,d.whole_image.luma_histogram_256,Boolean(region));$('lightinghisttitle').textContent=region?'Luma histogram · selected ROI vs full frame':'Luma histogram · full RGB frame';notice(photoActive?'LightingTrace measurements loaded for selected local photo':'LightingTrace read-only RGB measurements loaded for exact pair '+i);
 }catch(e){if(gen===lightingSeq){$('lightingmeasure').textContent='LightingTrace unavailable: '+e.message;notice('LightingTrace: '+e.message);}}}
function cloudStatus(message){
 const tool=$('cloudtool').value;
 $('cloudmeasurestatus').textContent=message||(tool==='distance'?(cloudSelection.length===0?'Distance · click point A':cloudSelection.length===1?'Point A selected · click a DIFFERENT point B':'Distance measured · click to start again'):
 tool==='plane'?'Plane · click a center point':tool==='surface'?'Surface · click a center point':'Inspect · click any visible point');
 $('cloudradius').closest('label').hidden=!(tool==='plane'||tool==='surface');
}
function clearCloudMeasurement(){cloudSelection=[];cloudMeasureSeq++;$('cloudmeasurement').textContent='Selection cleared. Choose a tool and click the cloud.';$('cloudjson').textContent='No measurement yet.';$('cloudpicked').textContent='';cloudStatus();paintCloud();}
function compactGeometry(result){
 const ids=result.original_vertex_indices.join(', ');
 if(result.instrument==='distance')return `Distance: ${result.distance_mm.toFixed(2)} mm\nVertices: ${ids}\nXYZ Δ: ${result.delta_xyz_m.map(x=>x.toFixed(4)).join(', ')} m`;
 if(result.instrument==='plane')return `Plane fit: ${result.neighborhood_vertices.toLocaleString()} original points\nRadius: ${result.radius_m} m\nRMS residual: ${(result.rms_orthogonal_residual_m*1000).toFixed(2)} mm\nNormal XYZ: ${result.normal_xyz.map(x=>x.toFixed(4)).join(', ')}`;
 if(result.instrument==='surface')return `Surface samples: ${result.neighborhood_vertices.toLocaleString()} original points\nRadius: ${result.radius_m} m\nNearest-neighbor median: ${(result.nearest_neighbor_m.median*1000).toFixed(2)} mm\nP95 spacing: ${(result.nearest_neighbor_m.p95*1000).toFixed(2)} mm`;
 return 'Measurement complete';
}
async function geometryClick(previewIndex){
 if(!cloud||mode!=='cloud')return;
 const instrument=$('cloudtool').value;
 const originalIndex=previewIndex*cloud.preview_stride;
 if(originalIndex>=cloud.total_vertices)return;
 if(instrument==='inspect'){
   $('cloudpicked').textContent=`Original vertex ${originalIndex}: (${cloud.xyz_m[previewIndex].map(x=>fmt(x,4)).join(', ')}) m`;
   cloudSelection=[originalIndex];cloudStatus('Inspect · original vertex '+originalIndex);paintCloud();return;
 }
 const i=current,sourceHash=cloud.sha256,serial=++cloudMeasureSeq;
 if(instrument==='distance'){
   if(cloudSelection.length>=2)cloudSelection=[];
   if(cloudSelection.length===1&&cloudSelection[0]===originalIndex){
     cloudStatus('Point B must be different from point A. Select a different visible vertex.');paintCloud();return;
   }
   cloudSelection.push(originalIndex);paintCloud();
   if(cloudSelection.length<2){$('cloudmeasurement').textContent=`Point A: vertex ${originalIndex}. Select a different point B.`;cloudStatus();return;}
 }else{cloudSelection=[originalIndex];paintCloud();}
 const radius=Number($('cloudradius').value);
 if(instrument!=='distance'&&(!Number.isFinite(radius)||radius<=0)){
   cloudStatus('Enter a positive neighborhood radius in meters.');return;
 }
 const selected=cloudSelection.slice();
 const query=new URLSearchParams({i:String(i),method:instrument,vertices:selected.join(','),sha256:sourceHash});
 if(instrument!=='distance')query.set('radius_m',String(radius));
 cloudStatus('Measuring original PLY vertices…');
 try{
   const result=await json('/api/geometry/measure?'+query.toString());
   if(serial!==cloudMeasureSeq||i!==current||mode!=='cloud'||cloud?.sha256!==sourceHash)return;
   $('cloudmeasurement').textContent=compactGeometry(result);
   $('cloudjson').textContent=JSON.stringify(result,null,2);
   $('cloudpicked').textContent=`Original vertex ${selected.join(' → ')}`;
   cloudStatus(instrument==='distance'?'Distance complete · click a new point A to measure again':`${instrument[0].toUpperCase()+instrument.slice(1)} complete · click another center to measure again`);
 }catch(e){if(serial===cloudMeasureSeq){cloudStatus('Measurement unavailable');$('cloudmeasurement').textContent='Measurement failed: '+e.message;}}
}
$('cloudtool').addEventListener('change',clearCloudMeasurement);
$('cloudclear').addEventListener('click',clearCloudMeasurement);
$('cloudview').addEventListener('pointerdown',e=>{drag={x:e.clientX,y:e.clientY,originX:e.clientX,originY:e.clientY,id:e.pointerId};$('cloudview').setPointerCapture(e.pointerId)});
$('cloudview').addEventListener('pointermove',e=>{if(!drag||e.pointerId!==drag.id)return;const dx=e.clientX-drag.x,dy=e.clientY-drag.y;rotationY+=dx*.007;rotationX+=dy*.007;drag.x=e.clientX;drag.y=e.clientY;paintCloud();});
$('cloudview').addEventListener('pointerup',e=>{if(!drag||e.pointerId!==drag.id)return;
 if(Math.hypot(e.clientX-drag.originX,e.clientY-drag.originY)<5&&cloud){const r=$('cloudview').getBoundingClientRect(),x=(e.clientX-r.left)*$('cloudview').width/r.width,y=(e.clientY-r.top)*$('cloudview').height/r.height;
 let best=null,dist=144;for(const [px,py,i] of lastCloudPoints){const d=(x-px)**2+(y-py)**2;if(d<dist){dist=d;best=i;}}
 if(best!==null)geometryClick(best);else $('cloudpicked').textContent='No preview point selected';}
 drag=null;});
// Normal mouse-wheel scroll is never intercepted: page scrolling works over the cloud.
$('cloudzoomin').addEventListener('click',()=>{zoom=Math.min(10,zoom*1.2);paintCloud();});
$('cloudzoomout').addEventListener('click',()=>{zoom=Math.max(.15,zoom/1.2);paintCloud();});
$('cloudreset').addEventListener('click',resetCloud);
$('depthview').addEventListener('click',async e=>{if(mode!=='depth')return;const r=e.target.getBoundingClientRect();
 const x=Math.floor((e.clientX-r.left)/r.width*512),y=Math.floor((e.clientY-r.top)/r.height*424);
 try{const d=await json(`/api/depth/sample?i=${current}&x=${x}&y=${y}`);$('depthpixel').textContent=`Depth pixel (${x},${y}): ${d.raw_depth_mm===null?'invalid':fmt(d.raw_depth_mm,2)+' mm'}`;}
 catch(e){$('depthpixel').textContent='Depth sample error: '+e.message;}});
$('depthload').addEventListener('click',async()=>{const i=current;$('depthload').disabled=true;notice('Explicitly replaying one depth frame; source recording stays read-only.');
 try{await json('/api/depth/export?i='+i,{method:'POST'});if(current===i)loadDepth(i);}
 catch(e){notice('Native depth export failed: '+e.message);$('depthload').disabled=false;}});
$('diagnosticline').addEventListener('click',async()=>{
 const line=$('diagnosticevents').value;if(!/^\d+$/.test(line))return;
 try{$('diagnosticsource').textContent=JSON.stringify(await json('/api/diagnostics/native-line?line='+line),null,2);}
 catch(e){$('diagnosticsource').textContent='Original evidence unavailable: '+e.message;}
});
$('cloudjump').addEventListener('click',()=>{const v=Number($('cloudframes').value);if(Number.isInteger(v))show(v);});
for(const v of ['rgb','depth','cloud','lighting'])$('tab'+v).addEventListener('click',()=>useTab(v));
$('prev').addEventListener('click',()=>show(current-1));$('next').addEventListener('click',()=>show(current+1));
$('slider').addEventListener('input',e=>show(Number(e.target.value)));
$('index').addEventListener('change',e=>show(Number(e.target.value)));
for(const v of ['left','right','lines'])$(v).addEventListener('change',paintPose);
window.addEventListener('keydown',e=>{if(['INPUT','SELECT','TEXTAREA'].includes(e.target.tagName))return;
 if(e.key==='ArrowRight')show(current+1);else if(e.key==='ArrowLeft')show(current-1)});
(async()=>{try{manifest=await json('/api/manifest');$('slider').max=manifest.total_pairs-1;
 $('cloudframes').replaceChildren();for(const i of manifest.ply_pairs){const o=document.createElement('option');o.value=i;o.textContent='Pair '+i;$('cloudframes').appendChild(o);}
 $('cloudjump').disabled=!manifest.ply_pairs.length;
 $('tablighting').hidden=!manifest.lightingtrace_available;
 $('photochooser').hidden=!manifest.photo_input_available;
 if(!manifest.total_pairs){for(const tab of ['rgb','depth','cloud'])$('tab'+tab).hidden=true;
   $('slider').closest('.controls').hidden=true;$('photoclear').hidden=true;}
 if(manifest.forensic_report_available){
   const d=await json('/api/diagnostics');$('diagnosticpanel').hidden=false;
   $('diagnosticsummary').textContent=JSON.stringify({diagnostic_assessment:d.diagnostic_assessment,summary:d.summary,report_sha256:d.report_sha256,same_recording:d.same_recording,mapping_note:d.mapping_note,limitations:d.limitations},null,2);
   $('diagnosticevents').replaceChildren();for(const e of d.parser_events){
     if(!Number.isInteger(e.source_line))continue;const o=document.createElement('option');o.value=e.source_line;
     o.textContent=`Log line ${e.source_line} · sequence ${e.previous_sequence} · accounted ${e.reported_lost_packets}`;
     $('diagnosticevents').appendChild(o);}
   $('diagnosticline').disabled=!$('diagnosticevents').options.length;
   $('diagnosticgaps').textContent=JSON.stringify(d.depth_gaps,null,2);
   $('diagnosticboundaries').textContent=JSON.stringify(d.unreconciled_ranges,null,2);
 }
 const start=new URLSearchParams(location.search).get('frame');
 if(manifest.total_pairs){await show(start!==null&&/^\d+$/.test(start)?Number(start):0);}
 else {useTab('lighting');notice('Photo-only examiner ready. Choose a local image.');}
 }catch(e){notice('Cannot open evidence: '+e.message);}})();
})();
</script><script>

</script>
<script>
/* KINECTTRACE_LIGHTING_RIGHT_PANEL_JS_V1 */
(function(){
  function ready(){
    const $=id=>document.getElementById(id);
    const chooser=$('photochooser'),status=$('photostatus'),graph=$('lightinggraphpanel');
    const report=$('lightingreport'),details=$('lightingdetails');
    if(!chooser||!status||!graph||!report)return;
    const priorParent=details||$('lightingpanel');
    const exportButton=document.createElement('button');
    exportButton.id='kt-export-report';exportButton.type='button';
    exportButton.textContent='Export JSON report';exportButton.disabled=true;
    chooser.appendChild(exportButton);
    exportButton.addEventListener('click',()=>{
      const data=window.ktLastLightingReport;
      if(!data||!document.body.classList.contains('kt-photo-mode'))return;
      const blob=new Blob([JSON.stringify(data,null,2)+'\n'],{type:'application/json'});
      const link=document.createElement('a'),uri=URL.createObjectURL(blob);
      link.href=uri;link.download='lightingtrace-photo-report.json';link.click();
      setTimeout(()=>URL.revokeObjectURL(uri),1000);
    });
    const note=Array.from(document.querySelectorAll('p.note')).find(p=>
      p.textContent.includes('2D circles are stored RGB pose estimates'));
    function refresh(){
      const isPhoto=Boolean($('tabrgb')?.hidden)||status.textContent.includes('SHA-256');
      document.body.classList.toggle('kt-photo-mode',isPhoto);
      for(const id of ['metadata','joints','source','modsource','summary']){
        const el=$(id);if(!el)continue;
        el.classList.toggle('kt-no-photo',isPhoto);
        if(el.previousElementSibling?.tagName==='H3')
          el.previousElementSibling.classList.toggle('kt-no-photo',isPhoto);
      }
      if(note)note.classList.toggle('kt-no-photo',isPhoto);
      if(isPhoto){
        if(graph.parentNode!==report)report.appendChild(graph);
        if(details)details.hidden=true;
      }else{
        if(priorParent&&graph.parentNode!==priorParent)priorParent.appendChild(graph);
        if(details)details.hidden=false;
      }
      exportButton.disabled=!isPhoto||!window.ktLastLightingReport;
    }
    refresh();
    new MutationObserver(refresh).observe(status,{childList:true,subtree:true,characterData:true});
    if($('tabrgb'))new MutationObserver(refresh).observe($('tabrgb'),{attributes:true,attributeFilter:['hidden']});
    const measures=$('lightingmeasure');
    if(measures)new MutationObserver(refresh).observe(measures,{childList:true,subtree:true,characterData:true});
    // Re-render canvas at its new displayed width whenever the right panel resizes.
    if(typeof ResizeObserver!=='undefined'){
      let timer=0;
      new ResizeObserver(()=>{
        if(!document.body.classList.contains('kt-photo-mode')||!window.ktLastLightingReport)return;
        clearTimeout(timer);timer=setTimeout(()=>{
          const d=window.ktLastLightingReport;
          const r=d.regions?.examiner_selection||null;
          if(typeof paintLightingHist==='function')
            paintLightingHist((r||d.whole_image).luma_histogram_256,d.whole_image.luma_histogram_256,Boolean(r));
        },80);
      }).observe(graph);
    }
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',ready,{once:true});else ready();
})();
/* END_KINECTTRACE_LIGHTING_RIGHT_PANEL_JS_V1 */
</script>
<script>
/* KINECTTRACE_RIGHT_PANEL_FINISH_JS_V1 */
(function(){
  function onReady(){
    const $=id=>document.getElementById(id);
    const section=$('lightingreport'),raw=$('lightingmeasure');
    if(!section||!raw||$('kt-measures'))return;
    const cards=document.createElement('div');cards.id='kt-measures';
    const technical=document.createElement('details');technical.className='kt-technical';
    const label=document.createElement('summary');label.textContent='Diagnostic report and scientific limitations';
    technical.appendChild(label);raw.parentNode.insertBefore(cards,raw);
    const provenance=$('lightingprovenance');
    const provenanceHeading=provenance.previousElementSibling;
    const details=document.createElement('details');
    details.className='kt-technical kt-provenance';
    const title=document.createElement('summary');
    title.textContent='Exact-frame provenance';
    details.appendChild(title);
    provenanceHeading.replaceWith(details);
    details.appendChild(provenance);

    raw.parentNode.insertBefore(technical,raw);technical.appendChild(raw);
    function node(tag,cls,txt){
      const e=document.createElement(tag);if(cls)e.className=cls;
      if(txt!==undefined)e.textContent=String(txt);return e;
    }
    function card(title,rows,description){
      const c=node('section','kt-measure-card');c.appendChild(node('h4','kt-section-title',title));
      const grid=node('div','kt-measure-grid');
      for(const [name,value] of rows){
        grid.appendChild(node('span','kt-measure-label',name));
        grid.appendChild(node('strong','kt-measure-value',value));
      }
      c.appendChild(grid);
      if(description)c.appendChild(node('p','kt-measure-summary',description));
      cards.appendChild(c);
    }
    const integer=n=>Number(n).toLocaleString('en-US');
    const num=(n,d=2)=>Number(n).toFixed(d);
    const percent=n=>num(Number(n)*100,3)+'%';
    let last=null;
    function render(){
      const d=window.ktLastLightingReport;
      if(!document.body.classList.contains('kt-photo-mode')||!d||d===last)return;
      if(!d.whole_image||!d.dimensions_wh||!d.regions)return;
      last=d;cards.replaceChildren();
      const roi=d.regions.examiner_selection||null, selected=roi||d.whole_image;
      const full=d.whole_image;
      const table=node('table','kt-comparison');
      const head=table.createTHead().insertRow();

      for(const title of ['Measurement','Full image','ROI']){
        head.appendChild(node('th','',title));
      }

      const rows=[
        ['Pixels',a=>integer(a.pixels)],
        ['Mean luma',a=>num(a.luma_mean)],
        ['Median luma',a=>num(a.luma_median)],
        ['Channel saturation (255)',a=>percent(a.any_channel_255_fraction)],
        ['Channel zero (0)',a=>percent(a.any_channel_zero_fraction)],
        ['P01 / P99',a=>num(a.luma_percentiles['1'])+
          ' / '+num(a.luma_percentiles['99'])]
      ];

      const tbody=table.createTBody();

      for(const [name,format] of rows){
        const row=tbody.insertRow();
        row.appendChild(node('th','',name));
        row.insertCell().textContent=format(full);
        row.insertCell().textContent=roi?format(roi):'—';
      }

      const panel=node('section','kt-measure-card');
      panel.appendChild(node('h4','kt-section-title',
        'Luminance measurements · 0–255'));
      panel.appendChild(node('p','kt-measure-summary',
        'Image: '+d.dimensions_wh.join(' × ')+' px'));
      panel.appendChild(table);
      panel.appendChild(node('p','kt-region-summary',
        roi?'ROI: '+roi.xywh.join(', '):'ROI: Not selected'));
      cards.appendChild(panel);

      card('Assessment',[
        ['Status',d.evaluation?.verdict||'NOT AVAILABLE']
      ],'Encoded image intensity; not a lux measurement.');
    }

    function retry(){requestAnimationFrame(render);}
    new MutationObserver(retry).observe(raw,{childList:true,subtree:true,characterData:true});
    new MutationObserver(retry).observe(document.body,{attributes:true,attributeFilter:['class']});
    retry();
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',onReady,{once:true});
  else onReady();
})();
/* END_KINECTTRACE_RIGHT_PANEL_FINISH_JS_V1 */
</script>
<script>

/* KT_PHOTO_COMPACT_RELEASE_JS_V1 */
(function(){
  function init(){
    const $=id=>document.getElementById(id);
    const chooser=$('photochooser'),controls=$('lightingcontrols'),selection=$('lightingselection');
    if(!chooser||!controls||!selection)return;
    let actions=$('kt-photo-actions');
    if(!actions){actions=document.createElement('span');actions.id='kt-photo-actions';chooser.appendChild(actions);}
    // Keep the controls at the top of the evidence workspace, visible during ROI work.
    actions.appendChild(controls);
    const photoMode=()=>document.body.classList.contains('kt-photo-mode');
    const fmt=()=>{
      if(!photoMode())return;
      const raw=selection.textContent.trim();
      const m=raw.match(/^Region\s*\[\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\]$/i);
      let text=null;
      if(m)text=`ROI: X ${m[1]} · Y ${m[2]} · ${m[3]} × ${m[4]} px`;
      else if(raw==='Whole RGB frame')text='Full photograph';
      if(text!==null&&text!==raw)selection.textContent=text;
    };
    new MutationObserver(fmt).observe(selection,{childList:true,subtree:true,characterData:true});
    new MutationObserver(fmt).observe(document.body,{attributes:true,attributeFilter:['class']});
    fmt();
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init,{once:true});
  else init();
})();
/* END_KT_PHOTO_COMPACT_RELEASE_JS_V1 */

</script>
</body></html>'''
