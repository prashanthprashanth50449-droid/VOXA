const API_BASE = "http://127.0.0.1:8000";
const fileInput = document.getElementById("videoFile");
const dropzone = document.getElementById("dropzone");
const fileInfo = document.getElementById("fileInfo");
const startBtn = document.getElementById("startBtn");
const statusBox = document.getElementById("status");
const results = document.getElementById("results");
let selectedFile = null;

function chooseFile(file){
  if(!file) return;
  selectedFile = file;
  fileInfo.hidden = false;
  fileInfo.textContent = `${file.name} · ${(file.size/1024/1024).toFixed(1)} MB`;
  startBtn.disabled = false;
  statusBox.textContent = "Video selected. Choose your languages and start translation.";
}
fileInput.addEventListener("change", e => chooseFile(e.target.files[0]));
["dragenter","dragover"].forEach(evt => dropzone.addEventListener(evt,e=>{e.preventDefault();dropzone.classList.add("drag")}));
["dragleave","drop"].forEach(evt => dropzone.addEventListener(evt,e=>{e.preventDefault();dropzone.classList.remove("drag")}));
dropzone.addEventListener("drop",e=>chooseFile(e.dataTransfer.files[0]));
document.querySelectorAll(".option").forEach(option=>{
  option.addEventListener("click",()=>{
    document.querySelectorAll(".option").forEach(o=>o.classList.remove("selected"));
    option.classList.add("selected");
    option.querySelector("input").checked=true;
  });
});

startBtn.addEventListener("click", async ()=>{
  if(!selectedFile) return;
  startBtn.disabled=true; results.hidden=true;
  statusBox.textContent="Uploading video…";
  try{
    const data=new FormData();
    data.append("file",selectedFile);
    data.append("source_language",document.getElementById("sourceLanguage").value);
    data.append("target_language",document.getElementById("targetLanguage").value);
    data.append("output_mode",document.querySelector('input[name="output"]:checked').value);
    const upload=await fetch(`${API_BASE}/api/upload`,{method:"POST",body:data});
    if(!upload.ok) throw new Error((await upload.json()).detail || "Upload failed");
    const job=await upload.json();
    statusBox.textContent="Upload complete. Recognizing, translating and generating audio. This can take a while…";
    const processed=await fetch(`${API_BASE}/api/process`,{
      method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({job_id:job.id})
    });
    const result=await processed.json();
    if(!processed.ok) throw new Error(result.detail || "Processing failed");
    statusBox.textContent=`Done! Detected source language: ${result.detected_language || "unknown"}.`;
    results.hidden=false;
    const links=[];
    if(result.result?.subtitle_url) links.push(`<a href="${API_BASE}${result.result.subtitle_url}" download>Download subtitles (.srt)</a>`);
    if(result.result?.dub_audio_url) links.push(`<a href="${API_BASE}${result.result.dub_audio_url}" download>Download dubbed audio (.mp3)</a>`);
    results.innerHTML=links.join("") || "Processing finished.";
  }catch(err){
    statusBox.textContent=`Could not process video: ${err.message}. Check that the backend is running and FFmpeg is installed.`;
  }finally{startBtn.disabled=false;}
});
