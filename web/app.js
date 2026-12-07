"use strict";

const $ = id => document.getElementById(id);
const token = location.hash.slice(1);
const charsets = {detailed:" .,:;irsXA253hMHGS#9B&@",simple:" .:-=+*#%@",binary:" 01"};
let file = null, job = null, meta = null, activeJob = null, xhr = null;
let busy = false, dirty = false, serial = 0, originalUrl = null;
let playing = true, started = performance.now(), offsetMs = 0, actualSize = false;
let lastFrame = -1, lastTitle = 0, originalTab = false;
const cache = new Map(), pending = new Map(), tiles = new Map();
const bodyCanvas = $("ascii-canvas"), body = bodyCanvas.getContext("2d");
const titleCanvas = $("title-canvas"), title = titleCanvas.getContext("2d");
let cellWidth = 6, cellHeight = 12;

async function api(path, options = {}) {
  const response = await fetch(path, {...options,headers:{"X-ASCII-Token":token,...options.headers}});
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "Не удалось выполнить операцию.");
  return result;
}
function notice(message, error = false) {
  $("notice").textContent = message;
  $("notice").classList.toggle("error", error);
  $("notice").hidden = !message;
}
function settings() {
  return {columns:Number($("columns").value),mode:$("mode").value,background:$("background").value,
    chars:$("charset").value === "custom" ? $("chars").value : charsets[$("charset").value],
    speed:Number($("speed").value),font_size:Number($("font-size").value),text:$("text").value,text_scale:Number($("text-scale").value)/100,
    effect:$("effect").value,brightness:Number($("brightness").value),contrast:Number($("contrast").value),
    gamma:Number($("gamma").value),invert:$("invert").checked,frame_step:Number($("frame-step").value)};
}
function setBusy(value) {
  busy = value;
  $("options-fields").disabled = value;
  $("file-input").disabled = value;
  $("convert").disabled = value || !file;
  document.querySelectorAll(".export").forEach(button => button.disabled = value || !meta || dirty);
  $("progress-panel").hidden = !value;
  $("cancel").disabled = false;
  if (value) { $("drop-overlay").hidden = true; }
  if (value) { $("progress").value = 0; $("download-link").hidden = true; notice(""); }
}
function markDirty() {
  for (const id of ["columns","brightness","contrast","gamma","speed"]) {
    $(id + "-value").textContent = $(id).value + (id === "speed" ? "×" : "");
  }
  $("text-scale-value").textContent = $("text-scale").value + "%";
  document.querySelectorAll("[data-columns]").forEach(button => button.classList.toggle("selected",button.dataset.columns === $("columns").value));
  $("custom-wrap").hidden = $("charset").value !== "custom";
  dirty = !!meta;
  $("dirty-note").hidden = !dirty;
  document.querySelectorAll(".export").forEach(button => button.disabled = busy || !meta || dirty);
}
function pickFile(value) {
  if (!value || busy) return;
  if (value.size > 100 * 1024 * 1024) { notice("Выбери файл размером до 100 МБ.", true); return; }
  file = value;
  $("file-label").textContent = value.name;
  if (originalUrl) URL.revokeObjectURL(originalUrl);
  originalUrl = URL.createObjectURL(value);
  $("original").src = originalUrl;
  $("convert").disabled = false;
  return convert();
}
function upload(path, value) {
  return new Promise((resolve,reject) => {
    const request = new XMLHttpRequest();
    xhr = request;
    request.open("POST",path);
    request.setRequestHeader("X-ASCII-Token",token);
    request.setRequestHeader("Content-Type","application/octet-stream");
    request.upload.onprogress = event => {
      if (event.lengthComputable) $("progress-message").textContent = `Загрузка: ${Math.round(event.loaded / event.total * 100)}%`;
    };
    request.onload = () => {
      xhr = null;
      let data;
      try { data = JSON.parse(request.responseText); } catch { reject(new Error("Не удалось прочитать ответ конвертера.")); return; }
      if (request.status >= 400) reject(new Error(data.error || "Ошибка загрузки.")); else resolve(data);
    };
    request.onerror = () => { xhr = null; reject(new Error("Соединение с конвертером прервалось.")); };
    request.onabort = () => { xhr = null; reject(new Error("Операция отменена.")); };
    request.send(value);
  });
}
async function waitTask(id, operation) {
  while (operation === serial) {
    const state = await api(`/api/state?id=${id}`);
    $("progress").value = state.progress;
    $("progress-message").textContent = state.message;
    if (state.status === "ready") return state;
    if (state.status === "error" || state.status === "cancelled") throw new Error(state.message);
    await new Promise(resolve => setTimeout(resolve,200));
  }
  throw new Error("Операция отменена.");
}
async function convert() {
  if (!file || busy) return;
  const operation = ++serial;
  setBusy(true);
  try {
    const params = new URLSearchParams({name:file.name,options:JSON.stringify(settings())});
    const result = await upload(`/api/convert?${params}`,file);
    activeJob = result.id;
    const state = await waitTask(result.id,operation);
    meta = state.animation;
    job = result.id;
    cache.clear(); pending.clear(); tiles.clear(); lastFrame = -1;
    dirty = false;
    $("dirty-note").hidden = true;
    $("grid-label").textContent = `${meta.columns} × ${meta.rows} символов`;
    $("result-name").textContent = meta.source_name;
    $("result-info").textContent = `${meta.frame_count} кадров · ${(meta.duration_ms / 1000).toFixed(2)} с · экспорт ${meta.output_size.join(" × ")} px`;
    $("timeline").max = meta.frame_count - 1;
    $("timeline").disabled = false; $("play").disabled = false; $("zoom").disabled = false;
    $("empty-state").hidden = true;
    $("canvas-scroll").hidden = originalTab;
    configureCanvas();
    offsetMs = 0; started = performance.now(); playing = true;
    $("play").textContent = "Ⅱ";
    $("duration-label").textContent = (meta.duration_ms / 1000).toFixed(2) + " с";
    await getFrame(0);
    prefetch(1);
  } catch (error) { notice(error.message,true); }
  finally { activeJob = null; setBusy(false); }
}
async function exportFile(kind) {
  if (!meta || busy || dirty) return;
  const operation = ++serial;
  setBusy(true);
  try {
    const result = await api(`/api/export?id=${job}&format=${kind}`,{method:"POST"});
    activeJob = result.id;
    const state = await waitTask(result.id,operation);
    const link = $("download-link");
    link.href = `/download?id=${result.id}&token=${encodeURIComponent(token)}`;
    link.download = state.filename;
    link.textContent = `Скачать ${state.filename} · ${(state.size / 1024 / 1024).toFixed(2)} МБ`;
    link.hidden = false;
    link.click();
    notice("Готово. Если скачивание не началось, нажми ссылку ниже.");
  } catch (error) { notice(error.message,true); }
  finally { activeJob = null; setBusy(false); }
}
async function getFrame(index) {
  if (cache.has(index)) return cache.get(index);
  if (pending.has(index)) return pending.get(index);
  const thisJob = job;
  const request = fetch(`/api/frame?id=${job}&index=${index}`,{headers:{"X-ASCII-Token":token}})
    .then(async response => {
      if (!response.ok) throw new Error("Не удалось загрузить кадр.");
      const cells = new Uint8Array(await response.arrayBuffer());
      if (job === thisJob) {
        cache.set(index,cells);
        while (cache.size > 80) cache.delete(cache.keys().next().value);
      }
      return cells;
    }).finally(() => { if (job === thisJob) pending.delete(index); });
  pending.set(index,request);
  return request;
}
function prefetch(index) {
  if (!meta) return;
  for (let i=0;i<4;i++) getFrame((index+i)%meta.frame_count).catch(() => {});
}
function configureCanvas() {
  const size = meta.options.font_size;
  body.font = `${size}px AsciiMono`;
  cellWidth = Math.max(1,Math.round(meta.output_size[0]/meta.columns));
  cellHeight = cellWidth * 2;
  bodyCanvas.width = meta.columns * cellWidth;
  bodyCanvas.height = meta.rows * cellHeight;
  titleCanvas.width = bodyCanvas.width;
  titleCanvas.height = meta.header_height;
  tiles.clear();
  fitCanvas();
}
function fitCanvas() {
  if (!meta) return;
  const area = $("preview-area");
  const total = bodyCanvas.height + titleCanvas.height;
  const scale = actualSize ? 1 : Math.min(1,(area.clientWidth-32)/bodyCanvas.width,(area.clientHeight-32)/total);
  $("canvas-stack").style.width = Math.max(1,bodyCanvas.width*scale) + "px";
  $("canvas-scroll").classList.toggle("actual",actualSize);
  $("zoom").textContent = actualSize ? "Вписать" : "100%";
}
function glyph(char,color) {
  const key = char * 256 + color;
  if (tiles.has(key)) return tiles.get(key);
  const canvas = document.createElement("canvas");
  canvas.width = cellWidth; canvas.height = cellHeight;
  const ctx = canvas.getContext("2d");
  ctx.font = `${meta.options.font_size}px AsciiMono`;
  ctx.textBaseline = "top";
  ctx.fillStyle = meta.palette[color];
  ctx.fillText(String.fromCharCode(char),0,0);
  tiles.set(key,canvas);
  return canvas;
}
function drawCells(cells) {
  body.fillStyle = meta.options.background;
  body.fillRect(0,0,bodyCanvas.width,bodyCanvas.height);
  for (let i=0;i<cells.length;i+=2) {
    if (cells[i]===32) continue;
    const p = i/2;
    body.drawImage(glyph(cells[i],cells[i+1]),(p%meta.columns)*cellWidth,Math.floor(p/meta.columns)*cellHeight);
  }
}
function hsv(h,s,v) {
  const f = n => {const k=(n+h*6)%6;return Math.round(v*(1-s*Math.max(0,Math.min(k,4-k,1)))*255);};
  return `rgb(${f(5)},${f(3)},${f(1)})`;
}
function drawTitle(seconds) {
  const options = meta.options;
  if (!options.text) return;
  title.fillStyle = options.background; title.fillRect(0,0,titleCanvas.width,titleCanvas.height);
  title.font = `${meta.title_size}px AsciiMono`; title.textBaseline="top";
  const advance=title.measureText("M").width, total=advance*options.text.length;
  let origin=(titleCanvas.width-total)/2;
  if (options.effect==="scroll" || total>titleCanvas.width-24) origin=titleCanvas.width-(seconds*titleCanvas.width*.08)%(total+titleCanvas.width*1.25);
  Array.from(options.text).forEach((char,index) => {
    let y=titleCanvas.height/3;
    if (options.effect==="wave") y+=Math.sin(seconds*4-index*.5)*meta.title_size*.3;
    title.fillStyle=options.mode!=="color" ? (options.background==="#ffffff"?"#000":"#fff") : hsv((index*.055+seconds*.12)%1,.55,1);
    title.fillText(char,origin+index*advance,y);
  });
}
function frameAt(elapsed) {
  let sum=0;
  for(let i=0;i<meta.durations.length;i++){sum+=meta.durations[i];if(elapsed<sum)return i;}
  return meta.frame_count-1;
}
function loop(now) {
  if(meta){
    const elapsed=(offsetMs+(playing?now-started:0))%meta.duration_ms;
    const index=frameAt(elapsed);
    if(index!==lastFrame){
      if(cache.has(index)){drawCells(cache.get(index));lastFrame=index;}
      else getFrame(index).catch(()=>{});
      prefetch(index+1);
    }
    if(now-lastTitle>33){drawTitle(elapsed/1000);lastTitle=now;}
    $("timeline").value=index;
    $("frame-label").textContent=`${index+1} / ${meta.frame_count}`;
  }
  requestAnimationFrame(loop);
}
$("settings").addEventListener("submit",event=>{event.preventDefault();convert();});
$("settings").addEventListener("input",markDirty);
$("settings").addEventListener("change",markDirty);
$("chars").value=charsets.detailed;
document.querySelectorAll("[data-columns]").forEach(button=>button.onclick=()=>{$("columns").value=button.dataset.columns;markDirty();});
$("drop-zone").onclick=()=>{if(!busy)$("file-input").click();};
function openPicker(){if(!busy)$("file-input").click();}
$("main-drop-zone").onclick=openPicker;
$("empty-open").onclick=event=>{event.stopPropagation();openPicker();};
$("main-drop-zone").onkeydown=event=>{if(event.key==="Enter"||event.key===" "){event.preventDefault();openPicker();}};
$("drop-zone").onkeydown=event=>{if(event.key==="Enter"||event.key===" "){event.preventDefault();$("file-input").click();}};
$("file-input").onchange=event=>pickFile(event.target.files[0]);
let dragDepth = 0;
function draggingFile(event) {
  return Array.from(event.dataTransfer?.types || []).includes("Files");
}
document.addEventListener("dragenter",event=>{
  if(!draggingFile(event))return;
  event.preventDefault();dragDepth++;
  if(!busy)$("drop-overlay").hidden=false;
});
document.addEventListener("dragover",event=>{
  if(!draggingFile(event))return;
  event.preventDefault();
  event.dataTransfer.dropEffect=busy?"none":"copy";
});
document.addEventListener("dragleave",event=>{
  if(!draggingFile(event))return;
  event.preventDefault();dragDepth=Math.max(0,dragDepth-1);
  if(!dragDepth)$("drop-overlay").hidden=true;
});
document.addEventListener("drop",event=>{
  if(!draggingFile(event)&&!event.dataTransfer?.files?.length)return;
  event.preventDefault();dragDepth=0;$("drop-overlay").hidden=true;
  if(!busy)return pickFile(event.dataTransfer.files[0]);
});
document.addEventListener("keydown",event=>{if(event.key==="Escape"){dragDepth=0;$("drop-overlay").hidden=true;}});
$("export-gif").onclick=()=>exportFile("gif");
$("export-python").onclick=()=>exportFile("python");
$("export-text").onclick=()=>exportFile("text");
$("cancel").onclick=async()=>{if(xhr)xhr.abort();else if(activeJob){$("cancel").disabled=true;await api(`/api/cancel?id=${activeJob}`,{method:"POST"}).catch(()=>{});}};
$("play").onclick=()=>{
  if(playing)offsetMs=(offsetMs+performance.now()-started)%meta.duration_ms;
  else started=performance.now();
  playing=!playing;$("play").textContent=playing?"Ⅱ":"▶";$("play").setAttribute("aria-label",playing?"Пауза":"Воспроизвести");
};
$("timeline").oninput=()=>{
  playing=false;$("play").textContent="▶";
  const index=Number($("timeline").value);
  offsetMs=meta.durations.slice(0,index).reduce((a,b)=>a+b,0);
  getFrame(index).catch(()=>{});lastFrame=-1;
};
$("zoom").onclick=()=>{actualSize=!actualSize;fitCanvas();};
$("tab-original").onclick=()=>{originalTab=true;$("tab-original").classList.add("active");$("tab-ascii").classList.remove("active");$("original-view").hidden=!file;$("canvas-scroll").hidden=true;};
$("tab-ascii").onclick=()=>{originalTab=false;$("tab-original").classList.remove("active");$("tab-ascii").classList.add("active");$("original-view").hidden=true;$("canvas-scroll").hidden=!meta;fitCanvas();};
$("exit").onclick=async()=>{try{await api("/api/shutdown",{method:"POST"});notice("Конвертер закрыт. Эту вкладку можно закрыть.");document.querySelectorAll("button,input,select").forEach(item=>item.disabled=true);}catch(error){notice(error.message,true);}};
new ResizeObserver(fitCanvas).observe($("preview-area"));
document.fonts.ready.then(()=>{if(meta){configureCanvas();lastFrame=-1;}requestAnimationFrame(loop);});
if(!token)notice("Открой конвертер через start.bat: нужен адрес из окна запуска.",true);
