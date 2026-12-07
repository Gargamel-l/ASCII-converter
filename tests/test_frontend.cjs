// Runs the client controller against the real HTTP API, with an in-memory DOM.
// Usage: node tests/test_frontend.cjs http://127.0.0.1:PORT/#TOKEN /path/to/fixture.gif
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const address = new URL(process.argv[2]);
const elements = new Map();
let paintCalls = 0, downloads = 0, animationCallback;
let pickerOpens = 0;
const documentEvents = new Map();
function element(id) {
  if (elements.has(id)) return elements.get(id);
  const classes = new Set();
  const context = {
    font:"", fillStyle:"", textBaseline:"", measureText:text=>({width:text.length*6}),
    fillRect:()=>{}, fillText:()=>{paintCalls++;}, drawImage:()=>{paintCalls++;},
  };
  const result = {
    id, value:"", textContent:"", hidden:true, disabled:false, checked:false,
    style:{},dataset:{},files:[],clientWidth:1000,clientHeight:700,
    classList:{toggle:(key,value)=>value?classes.add(key):classes.delete(key),add:key=>classes.add(key),remove:key=>classes.delete(key)},
    addEventListener:()=>{},setAttribute:()=>{},getContext:()=>context,
    click:()=>{if(id==="download-link") downloads++;if(id==="file-input")pickerOpens++;},
  };
  elements.set(id,result);
  return result;
}
const defaults = {columns:"200",mode:"color",background:"#000000",charset:"detailed",speed:"1","font-size":"10",text:"МЯУ!","text-scale":"4",effect:"wave",brightness:"1",contrast:"1.1",gamma:"0.85","frame-step":"1"};
for (const [id,value] of Object.entries(defaults)) element(id).value=value;
const exportButtons = ["export-gif","export-python","export-text"].map(element);
const presets = [120,200,304,400].map(value=>{const el=element("preset"+value);el.dataset.columns=String(value);return el;});

function apiFetch(url, options) { return fetch(new URL(url,address),options); }
class Request {
  constructor(){this.upload={};this.headers={};this.controller=new AbortController();}
  open(method,url){this.method=method;this.url=url;}
  setRequestHeader(key,value){this.headers[key]=value;}
  async send(body){
    try{
      if(this.upload.onprogress)this.upload.onprogress({lengthComputable:true,loaded:body.size,total:body.size});
      const response=await apiFetch(this.url,{method:this.method,headers:this.headers,body,signal:this.controller.signal});
      this.status=response.status;this.responseText=await response.text();this.onload();
    }catch(error){if(error.name==="AbortError")this.onabort();else this.onerror();}
  }
  abort(){this.controller.abort();}
}
const sandbox = {
  document:{getElementById:element,createElement:()=>element("tile"+Math.random()),querySelectorAll:selector=>selector===".export"?exportButtons:selector==="[data-columns]"?presets:[],fonts:{ready:Promise.resolve()},addEventListener:(name,handler)=>documentEvents.set(name,handler)},
  location:{hash:address.hash},performance,fetch:apiFetch,XMLHttpRequest:Request,
  ResizeObserver:class{observe(){}},URLSearchParams,URL:{createObjectURL:()=>"blob:fixture",revokeObjectURL:()=>{}},
  requestAnimationFrame:callback=>{animationCallback=callback;},setTimeout,clearTimeout,console,
  fixtureFile:Object.assign(new Blob([fs.readFileSync(process.argv[3])],{type:"image/gif"}),{name:"test.gif"}),
};
const context = vm.createContext(sandbox);
const source = fs.readFileSync(path.join(__dirname,"../web/app.js"),"utf8");
vm.runInContext(source,context);
const run = code=>vm.runInContext(code,context);

(async()=>{
  element("main-drop-zone").onclick();
  assert.equal(pickerOpens,1);
  element("main-drop-zone").onkeydown({key:"Enter",preventDefault(){}});
  assert.equal(pickerOpens,2);
  let prevented=0;
  const drag={dataTransfer:{types:["Files"],files:[sandbox.fixtureFile]},preventDefault:()=>{prevented++;}};
  documentEvents.get("dragenter")(drag);
  assert.equal(element("drop-overlay").hidden,false);
  documentEvents.get("dragenter")(drag);
  documentEvents.get("dragleave")(drag);
  assert.equal(element("drop-overlay").hidden,false);
  documentEvents.get("dragover")(drag);
  assert.equal(drag.dataTransfer.dropEffect,"copy");
  const before=prevented;
  documentEvents.get("dragover")({dataTransfer:{types:["text/plain"]},preventDefault:()=>{prevented++;}});
  assert.equal(prevented,before);
  await documentEvents.get("drop")(drag);
  assert.equal(element("drop-overlay").hidden,true);
  assert.ok(prevented>=5);
  assert.ok(run("meta"),element("notice").textContent);
  assert.equal(run("meta.frame_count"),4);
  assert.equal(run("meta.columns"),200);
  assert.equal(run("meta.duration_ms"),400);
  assert.equal(element("export-gif").disabled,false);
  animationCallback(performance.now());
  assert.ok(paintCalls>0);
  assert.ok(element("frame-label").textContent.includes("/ 4"));
  const smallTitle=run("meta.title_size"),smallHeader=element("title-canvas").height;
  element("columns").value="400";run("markDirty()");await run("convert()");
  assert.equal(run("meta.title_size"),smallTitle*2);
  assert.equal(element("title-canvas").height,smallHeader*2);
  element("text-scale").value="8";run("markDirty()");await run("convert()");
  assert.equal(run("meta.title_size"),smallTitle*4);
  element("text-scale").value="4";
  element("text").value="МЯУ!";
  element("columns").value="304";
  element("mode").value="gray";
  run("markDirty()");
  assert.equal(element("export-gif").disabled,true);
  await run("convert()");
  assert.equal(run("meta.columns"),304);
  assert.equal(run("meta.options.text"),"МЯУ!");
  assert.equal(run("meta.options.mode"),"gray");
  element("play").onclick();
  assert.equal(run("playing"),false);
  element("timeline").value="2";
  element("timeline").oninput();
  assert.equal(run("offsetMs"),120);
  element("zoom").onclick();
  assert.equal(run("actualSize"),true);
  element("tab-original").onclick();
  assert.equal(run("originalTab"),true);
  element("tab-ascii").onclick();
  assert.equal(run("originalTab"),false);
  for(const kind of ["gif","python","text"]){
    await run(`exportFile(${JSON.stringify(kind)})`);
    assert.equal(element("download-link").hidden,false);
    const response=await apiFetch(element("download-link").href);
    assert.equal(response.status,200);
    const bytes=Buffer.from(await response.arrayBuffer());
    if(kind==="gif")assert.equal(bytes.subarray(0,3).toString(),"GIF");
    else assert.equal(bytes.subarray(0,2).toString(),"PK");
  }
  assert.equal(downloads,3);
  element("charset").value="custom";element("chars").value="\u0000";
  run("markDirty()");
  await run("convert()");
  assert.equal(element("notice").hidden,false);
  assert.equal(run("busy"),false);
  assert.ok(element("notice").textContent.length>0);
  console.log("PASS: page-wide file drop, picker, proportional title, preview, playback, seek, zoom, tabs, console export, GIF, TXT, validation");
})().catch(error=>{console.error(error);process.exitCode=1;});
