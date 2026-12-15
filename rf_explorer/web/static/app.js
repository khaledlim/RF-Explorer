'use strict';
const token = document.querySelector('meta[name="rf-token"]').content;
const byId = id => document.getElementById(id);
const themeToggle = byId('theme-toggle');
const reportFrames = [byId('report-frame'),byId('sbom-frame')];
let themePreference = localStorage.getItem('rf-theme');
function sendReportTheme(target){
	target?.postMessage({type:'rf-report-theme',theme:document.documentElement.dataset.theme}, '*');
}
function applyTheme(){
	const dark = themePreference !== 'light';
	document.documentElement.dataset.theme = dark ? 'dark' : 'light';
	themeToggle.title = dark ? 'Switch to light mode' : 'Switch to dark mode';
	themeToggle.setAttribute('aria-label',themeToggle.title);
	for(const frame of reportFrames)sendReportTheme(frame.contentWindow);
}
themeToggle.addEventListener('click',()=>{
	themePreference = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
	localStorage.setItem('rf-theme',themePreference);
	applyTheme();
});
window.addEventListener('message',event=>{
	if(event.data?.type === 'rf-report-theme-ready' && reportFrames.some(frame=>frame.contentWindow === event.source)){
		sendReportTheme(event.source);
	}
});
const auditFrame = byId('report-frame');
function canOpenVSCode(){
	return ['localhost','127.0.0.1','[::1]'].includes(location.hostname)
		&& state.audit?.status === 'completed' && state.audit.data?.vscode_diagnostics;
}
const openVSCode = byId('open-vscode');
function updateVSCodeLink(){
	openVSCode.hidden = !canOpenVSCode();
	if(openVSCode.hidden){
		openVSCode.removeAttribute('href');
	}else{
		const query = new URLSearchParams({report:state.audit.data.vscode_diagnostics});
		openVSCode.href = `vscode://khaled-limam.rf-explorer/import?${query}`;
	}
}
openVSCode.addEventListener('click',()=>{
	notice('Approve opening VS Code in your browser. If nothing opens, install VS Code and the RF Explorer Diagnostics extension, then check the vscode:// protocol association.');
});
auditFrame.addEventListener('load',()=>{
	if(canOpenVSCode())auditFrame.contentWindow.postMessage({type:'rf-vscode-available'}, '*');
});
window.addEventListener('message',event=>{
	if(event.source !== auditFrame.contentWindow || event.data?.type !== 'rf-vscode-open' || !canOpenVSCode())return;
	openVSCode.click();
});
applyTheme();
const state = {audit:null, output:'report', library:null, search:[], environment:null, environmentLoading:false, environmentUpdated:0, environmentPackageRequest:0, directory:null, directoryRequest:0, directoryTarget:'project-path', sbom:null, sbomOutput:'report', interpreter:localStorage.getItem('rf-interpreter')||'', interpreters:[], page:'audits', configText:'', latest:{}, waiting:new Set(), timer:null};
function icons(){if(window.lucide) lucide.createIcons();}
function notice(message,error=false){const node=byId('notice');node.hidden=!message;node.textContent=message;node.classList.toggle('error',error);}
function busy(button,value){button.disabled=value;button.classList.toggle('busy',value);}
function updateWaitCursor(){document.documentElement.classList.toggle('operation-wait',state.waiting.size>0||(state.page==='environment'&&state.environmentLoading));}
function setOperationWaiting(identity,active){if(active)state.waiting.add(identity);else state.waiting.delete(identity);updateWaitCursor();}
async function api(path,options={}){const response=await fetch(path,{...options,headers:{'X-RF-Token':token,'Content-Type':'application/json',...options.headers}});if(!response.ok){let detail='Request failed';try{detail=(await response.json()).detail||detail;}catch{}throw new Error(typeof detail==='string'?detail:JSON.stringify(detail));}return response.json();}
async function restoreEnvironmentCache({autoScan=false}={}){
	const target=state.interpreter;
	try{
		const cached=await api('/api/environment/cache?target='+encodeURIComponent(target));
		if(target!==state.interpreter||state.environmentLoading)return;
		if(cached.data)renderEnvironment(cached.data);
		if(cached.task){
			beginEnvironmentScan();
			watchTask(cached.task.id,'environment');
		}else if(autoScan&&!cached.data){
			scanEnvironment({background:true});
		}
	}catch(error){
		if(target===state.interpreter&&!state.environmentLoading)showEnvironmentScanError(error.message);
	}
}
document.addEventListener('htmx:configRequest',event=>event.detail.headers['X-RF-Token']=token);
document.addEventListener('htmx:afterSwap',icons);
function changePage(name){state.page=name;updateWaitCursor();byId('interpreter-picker').hidden=!['libraries','search','environment','sbom'].includes(name);byId('environment-button').hidden=name!=='environment';document.querySelectorAll('.page').forEach(node=>node.hidden=node.id!=='page-'+name);document.querySelectorAll('[data-page]').forEach(node=>node.classList.toggle('active',node.dataset.page===name));byId('page-title').textContent={audits:'Repository audits',libraries:'Library explorer',search:'Keyword search',environment:'Environment',sbom:'SBOM & Vulnerability'}[name];notice('');}
document.querySelectorAll('[data-page]').forEach(button=>button.addEventListener('click',()=>changePage(button.dataset.page)));
document.querySelectorAll('input[name=source]').forEach(input=>input.addEventListener('change',()=>{byId('local-source').hidden=input.value!=='local';byId('git-source').hidden=input.value!=='git';}));
function artifact(identity,name,download=false){return `/artifacts/${identity}/${name}${download?'?download=true':''}`;}
function resetArtifactLinks(){for(const id of ['open-report','download-report','download-log','download-json'])byId(id).hidden=true;updateVSCodeLink();}
function setStats(data){const node=byId('audit-stats');node.replaceChildren();node.hidden=!data;if(!data)return;for(const [label,value] of [['Tests',data.summary.tests||0],['Resources',data.resources||0],['Keywords',data.summary.keywords||0],['Robocop findings',data.findings||0]]){const stat=document.createElement('div');stat.className='stat';const number=document.createElement('strong');number.textContent=value;const caption=document.createElement('span');caption.textContent=label;stat.append(number,caption);node.append(stat);}}
function showAudit(task){state.audit=task;byId('audit-name').textContent=task.label;const badge=byId('audit-status');badge.textContent=task.status;badge.className='badge '+task.status;byId('cancel-audit').hidden=!['queued','running'].includes(task.status);const ready=task.status==='completed';byId('audit-empty').hidden=ready;byId('report-frame').hidden=!ready;byId('audit-message').textContent=task.error||({queued:'Queued for execution.',running:'Audit in progress. The report will appear here when it is ready.',cancelled:'This audit was cancelled.'}[task.status]||'');setStats(ready?task.data:null);resetArtifactLinks();if(ready){const url=artifact(task.id,'report.html');if(byId('report-frame').dataset.job!==task.id){byId('report-frame').src=url;byId('report-frame').dataset.job=task.id;}for(const [id,name,download] of [['open-report','report.html',false],['download-report','report.html',true],['download-log','robocop.log',true],['download-json','audit.json',true]]){byId(id).href=artifact(task.id,name,download);byId(id).hidden=false;}if(task.data.robocop_status!=='complete'&&task.data.robocop_status!=='disabled')notice(task.data.robocop_message||'Robocop is unavailable; the repository report is still available.',true);}if(state.output!=='report')refreshLog();}
async function refreshLog(){if(!state.audit)return;try{const data=await api(`/api/tasks/${state.audit.id}/log?raw=false`);byId('worker-panel').textContent=data.text||'No output yet.';}catch(error){notice(error.message,true);}}
document.querySelectorAll('[data-output]').forEach(button=>button.addEventListener('click',()=>{state.output=button.dataset.output;document.querySelectorAll('[data-output]').forEach(node=>node.classList.toggle('active',node===button));byId('report-panel').hidden=state.output!=='report';byId('worker-panel').hidden=state.output!=='worker';if(state.output!=='report')refreshLog();}));
async function watchTask(identity,kind){
	state.latest[kind]=identity;
	const waitToken=['audit','search','library','sbom'].includes(kind)?Symbol(identity):null;
	if(waitToken)setOperationWaiting(waitToken,true);
	try{
		while(state.latest[kind]===identity){
			let task;
			try{task=await api('/api/tasks/'+identity);}catch(error){
				if(state.latest[kind]!==identity)return;
				if(kind==='environment')showEnvironmentScanError(error.message);
				else notice(error.message,true);
				return;
			}
			if(state.latest[kind]!==identity)return;
			if(kind==='audit'&&state.audit?.id===identity)showAudit(task);
			if(kind==='sbom'&&state.sbom?.id===identity)showSbom(task);
			if(['completed','failed','cancelled'].includes(task.status)){
				document.dispatchEvent(new Event('taskCreated'));
				if(kind==='library')busy(byId('library-form').querySelector('button[type=submit]'),false);
				if(kind==='search')busy(byId('search-form').querySelector('button[type=submit]'),false);
				if(kind==='environment'){
					if(task.status==='completed')finishEnvironmentScan();
					else showEnvironmentScanError(task.error||'Scan cancelled.');
				}
				if(task.status==='completed'){if(kind==='library')renderLibrary(task.data,identity);if(kind==='search')renderSearch(task.data);if(kind==='environment'&&(task.target||'')===state.interpreter)renderEnvironment(task.data);}
				else if(!['audit','sbom','environment'].includes(kind))notice(task.error||'Task cancelled.',true);
				return;
			}
			await new Promise(resolve=>setTimeout(resolve,1200));
		}
	}finally{if(waitToken)setOperationWaiting(waitToken,false);}
}
async function startTask(payload,{background=false}={}){if(!background)notice('');const task=await api('/api/tasks',{method:'POST',body:JSON.stringify(payload)});if(payload.kind==='audit')showAudit(task);if(payload.kind==='sbom')showSbom(task);if(payload.kind!=='environment'||payload.target===state.interpreter)watchTask(task.id,payload.kind);document.dispatchEvent(new Event('taskCreated'));return task;}
byId('audit-form').addEventListener('submit',async event=>{event.preventDefault();const button=byId('run-audit');busy(button,true);try{const source=document.querySelector('input[name=source]:checked').value;await startTask({kind:'audit',source,path:byId('project-path').value.trim(),url:byId('project-url').value.trim(),branch:byId('project-branch').value.trim(),git_username:byId('git-username').value.trim(),git_secret:byId('git-secret').value,options:[...document.querySelectorAll('input[name=options]:checked')].map(input=>input.value),library:byId('library-filter').value.trim(),language:byId('report-language').value,robocop:byId('enable-robocop').checked,config_path:byId('config-path').value.trim(),config_text:state.configText,embed_artifacts:byId('embed-artifacts').checked});}catch(error){notice(error.message,true);}finally{busy(button,false);}});
byId('cancel-audit').addEventListener('click',async()=>{if(!state.audit)return;try{showAudit(await api(`/api/tasks/${state.audit.id}/cancel`,{method:'POST'}));}catch(error){notice(error.message,true);}});
document.addEventListener('click',async event=>{const button=event.target.closest('[data-job]');if(!button)return;try{const task=await api('/api/tasks/'+button.dataset.job);if(task.kind==='sbom'){changePage('sbom');showSbom(task);if(['running','queued'].includes(task.status))watchTask(task.id,'sbom');}else{changePage('audits');showAudit(task);if(['running','queued'].includes(task.status))watchTask(task.id,'audit');}}catch(error){notice(error.message,true);}});
document.addEventListener('click',async event=>{const button=event.target.closest('[data-delete-job]');if(!button)return;const identity=button.dataset.deleteJob;if(!window.confirm('Delete this entry and its stored files?'))return;button.disabled=true;try{await api('/api/tasks/'+identity,{method:'DELETE'});document.dispatchEvent(new Event('taskCreated'));}catch(error){button.disabled=false;notice(error.message,true);}});
byId('config-file').addEventListener('change',async event=>{const file=event.target.files[0];if(!file)return;if(file.size>1000000){notice('Configuration must be smaller than 1 MB.',true);event.target.value='';return;}state.configText=await file.text();byId('config-file-label').textContent=file.name;byId('clear-config').hidden=false;byId('config-path').disabled=true;});
byId('clear-config').addEventListener('click',()=>{state.configText='';byId('config-file').value='';byId('config-file-label').textContent='Upload TOML configuration';byId('clear-config').hidden=true;byId('config-path').disabled=false;});
async function browse(path){
	const request=++state.directoryRequest;const list=byId('directory-children');list.replaceChildren();list.textContent='Loading subdirectories...';
	try{
		const data=await api('/api/directories'+(path?'?path='+encodeURIComponent(path):''));
		if(request!==state.directoryRequest)return;
		state.directory=data;byId('directory-path').value=data.path;list.replaceChildren();
		data.children.forEach((name,index)=>{const button=document.createElement('button');button.className='directory-entry';button.type='button';const icon=document.createElement('i');icon.dataset.lucide='folder';const text=document.createElement('span');text.textContent=name;button.append(icon,text);button.addEventListener('click',()=>browse(data.child_paths[index]).catch(error=>notice(error.message,true)));list.append(button);});
		if(!data.children.length)list.textContent='No subdirectories.';
		icons();
	}catch(error){if(request===state.directoryRequest)list.textContent='Could not load subdirectories.';throw error;}
}
byId('browse-directory').addEventListener('click',async()=>{state.directoryTarget='project-path';try{await browse(byId('project-path').value.trim()||null);byId('directory-dialog').showModal();}catch(error){notice(error.message,true);}});
function navigateDirectory(){browse(byId('directory-path').value.trim()).catch(error=>notice(error.message,true));}
byId('directory-path-form').addEventListener('submit',event=>{event.preventDefault();navigateDirectory();});
byId('go-directory').addEventListener('click',navigateDirectory);
byId('close-directory').addEventListener('click',()=>byId('directory-dialog').close());
byId('directory-parent').addEventListener('click',()=>browse(state.directory.parent).catch(error=>notice(error.message,true)));
byId('select-directory').addEventListener('click',()=>{byId(state.directoryTarget).value=state.directory.path;byId('directory-dialog').close();});
function showSbom(task){
	state.sbom=task;byId('sbom-name').textContent=task.label;
	const badge=byId('sbom-status');badge.textContent=task.status;badge.className='badge '+task.status;
	byId('cancel-sbom').hidden=!['queued','running'].includes(task.status);
	const ready=task.status==='completed';byId('sbom-empty').hidden=ready;byId('sbom-frame').hidden=!ready;
	byId('sbom-message').textContent=task.error||({queued:'Queued for execution.',running:'Collecting the CycloneDX inventory. The report will appear here when it is ready.',cancelled:'This SBOM was cancelled.'}[task.status]||'');
	const stats=byId('sbom-stats');stats.replaceChildren();stats.hidden=!ready;
	if(ready){for(const [label,value] of [['Components',task.data.components],['Dependencies',task.data.relationships],['Affected components',task.data.audited?task.data.affected:'—'],['Advisories',task.data.audited?task.data.advisories:'Not audited']]){const stat=document.createElement('div');stat.className='stat';const number=document.createElement('strong');number.textContent=value;const caption=document.createElement('span');caption.textContent=label;stat.append(number,caption);stats.append(stat);}}
	const artifacts=ready?task.data.artifacts:[];
	for(const [id,name,download] of [['sbom-open','sbom-report.html',false],['sbom-html','sbom-report.html',true],['sbom-excel','sbom-report.xlsx',true],['sbom-json','sbom.cdx.json',true],['sbom-vulnerabilities','vulnerabilities.json',true]]){const link=byId(id);link.hidden=!artifacts.includes(name);if(!link.hidden)link.href=artifact(task.id,name,download);}
	if(ready&&byId('sbom-frame').dataset.job!==task.id){byId('sbom-frame').src=artifact(task.id,'sbom-report.html');byId('sbom-frame').dataset.job=task.id;}
	if(state.sbomOutput!=='report')refreshSbomLog();
}
async function refreshSbomLog(){if(!state.sbom)return;try{const data=await api(`/api/tasks/${state.sbom.id}/log?raw=false`);byId('sbom-log').textContent=data.text||'No output yet.';}catch(error){notice(error.message,true);}}
document.querySelectorAll('[data-sbom-output]').forEach(button=>button.addEventListener('click',()=>{state.sbomOutput=button.dataset.sbomOutput;document.querySelectorAll('[data-sbom-output]').forEach(node=>node.classList.toggle('active',node===button));byId('sbom-report-panel').hidden=state.sbomOutput!=='report';byId('sbom-log').hidden=state.sbomOutput!=='worker';if(state.sbomOutput==='worker')refreshSbomLog();}));
byId('sbom-form').addEventListener('submit',async event=>{event.preventDefault();const button=byId('run-sbom');busy(button,true);try{await startTask({kind:'sbom',target:byId('sbom-target').value.trim()||state.interpreter,library:byId('sbom-library').value.trim(),vulnerabilities:byId('sbom-audit').checked});}catch(error){notice(error.message,true);}finally{busy(button,false);}});
byId('cancel-sbom').addEventListener('click',async()=>{if(!state.sbom)return;try{showSbom(await api(`/api/tasks/${state.sbom.id}/cancel`,{method:'POST'}));}catch(error){notice(error.message,true);}});
byId('sbom-browse').addEventListener('click',async()=>{state.directoryTarget='sbom-target';try{await browse(byId('sbom-target').value.trim()||null).catch(()=>browse(null));byId('directory-dialog').showModal();}catch(error){notice(error.message,true);}});
function docView(container,title,doc,args=[],meta=[],docHtml=null){
	container.replaceChildren();
	const heading=document.createElement('h2');heading.textContent=title;container.append(heading);
	if(meta.length){const info=document.createElement('div');info.className='doc-meta';for(const value of meta.filter(Boolean)){const badge=document.createElement('span');badge.className='badge';badge.textContent=value;info.append(badge);}container.append(info);}
	if(args.length&&docHtml!==null){
		const section=document.createElement('h3');section.textContent='Arguments';container.append(section);
		const wrapper=document.createElement('div');wrapper.className='doc-table-wrap';
		const table=document.createElement('table');table.className='doc-arguments';
		const head=table.createTHead().insertRow();for(const label of ['Name','Type','Default']){const cell=document.createElement('th');cell.textContent=label;head.append(cell);}
		const body=table.createTBody();
		for(const argument of args){const raw=String(argument);const equal=raw.indexOf('=');const left=(equal<0?raw:raw.slice(0,equal)).trim();const colon=left.indexOf(':');const values=[(colon<0?left:left.slice(0,colon)).trim(),colon<0?'':left.slice(colon+1).trim(),equal<0?'':raw.slice(equal+1).trim()];const row=body.insertRow();for(const value of values)row.insertCell().textContent=value;}
		wrapper.append(table);container.append(wrapper);
	}else if(args.length){const signature=document.createElement('pre');signature.className='signature';signature.textContent=args.join('\n');container.append(signature);}
	if(docHtml!==null){
		const content=document.createElement('article');content.className='rich-doc';
		if(docHtml)content.innerHTML=docHtml;else content.textContent='No documentation available.';
		container.append(content);
	}else{const content=document.createElement('pre');content.className='doc-content';content.textContent=doc||'No documentation available.';container.append(content);}
}
function memberList(container,entries,onSelect,filter='',withLibrary=false){container.replaceChildren();const query=filter.toLowerCase();for(const entry of entries.filter(entry=>(entry.name+' '+(entry.library||'')).toLowerCase().includes(query))){const button=document.createElement('button');button.type='button';button.className='entry';button.textContent=entry.name;if(withLibrary){const library=document.createElement('small');library.textContent=entry.library;button.append(library);}button.addEventListener('click',()=>{container.querySelectorAll('.entry').forEach(item=>item.classList.remove('active'));byId('library-overview').classList.remove('active');button.classList.add('active');onSelect(entry);});container.append(button);}if(!container.childElementCount){const empty=document.createElement('div');empty.className='empty-list';empty.textContent='No matching members.';container.append(empty);}}
function updateLibrarySuggestions(){const python=byId('library-language').value==='python';const list=byId('library-suggestions');list.replaceChildren();const items=state.environment?(python?state.environment.python:robotLibraries(state.environment)):[];for(const name of [...new Set(items.map(item=>item[0]))].sort((a,b)=>a.localeCompare(b,undefined,{sensitivity:'base'}))){const option=document.createElement('option');option.value=name;list.append(option);}}
function updateMemberLabels(){const python=byId('library-language').value==='python';byId('member-title').textContent=python?'Modules':'Keywords';byId('member-filter').placeholder=python?'Filter modules...':'Filter keywords...';byId('library-name').placeholder=python?'pandas, requests, os':'SeleniumLibrary, BuiltIn, Browser';updateLibrarySuggestions();}
document.querySelectorAll('[data-clear]').forEach(button=>button.addEventListener('click',()=>{const input=byId(button.dataset.clear);input.value='';input.dispatchEvent(new Event('input',{bubbles:true}));input.focus();}));
byId('library-language').addEventListener('change',()=>{byId('library-name').value='';updateMemberLabels();});
updateMemberLabels();
function renderLibrary(data,identity){state.library=data;byId('member-count').textContent=data.entries.length;byId('member-filter').value='';const open=byId('open-libdoc');open.hidden=!data.libdoc_artifact;open.href=data.libdoc_artifact?`/artifacts/${identity}/${data.libdoc_artifact}`:'';const download=byId('download-libdoc');download.hidden=!data.libdoc_artifact;download.download=data.libdoc_filename||'library-libdoc.html';download.href=data.libdoc_artifact?`/artifacts/${identity}/${data.libdoc_artifact}?download=true`:'';const container=byId('library-members');memberList(container,data.entries,entry=>docView(byId('library-documentation'),entry.name,entry.doc,entry.args,[data.name],entry.doc_html));const overview=byId('library-overview');overview.hidden=false;const showOverview=()=>{container.querySelectorAll('.entry').forEach(item=>item.classList.remove('active'));overview.classList.add('active');docView(byId('library-documentation'),data.name,data.doc,[],[data.version,data.scope],data.doc_html);};overview.onclick=showOverview;showOverview();notice('Library loaded: '+data.name);}
byId('library-form').addEventListener('submit',async event=>{event.preventDefault();const button=event.target.querySelector('button[type=submit]');byId('open-libdoc').hidden=true;byId('download-libdoc').hidden=true;busy(button,true);try{await startTask({kind:'library',name:byId('library-name').value.trim(),language:byId('library-language').value,target:state.interpreter});}catch(error){busy(button,false);notice(error.message,true);}});
byId('member-filter').addEventListener('input',()=>{if(state.library)memberList(byId('library-members'),state.library.entries,entry=>docView(byId('library-documentation'),entry.name,entry.doc,entry.args,[state.library.name],entry.doc_html),byId('member-filter').value);});
function renderSearch(data){state.search=data.entries;byId('search-count').textContent=data.total;byId('search-filter').value='';memberList(byId('search-members'),state.search,entry=>docView(byId('search-documentation'),entry.name,entry.doc,entry.args,[entry.library],entry.doc_html),'',true);if(data.entries.length)docView(byId('search-documentation'),data.entries[0].name,data.entries[0].doc,data.entries[0].args,[data.entries[0].library],data.entries[0].doc_html);else docView(byId('search-documentation'),'No matching keywords','');notice(data.truncated?'Showing the first 2,000 matches. Narrow your search.':data.total+' matching keywords.');}
byId('search-form').addEventListener('submit',async event=>{event.preventDefault();const button=event.target.querySelector('button[type=submit]');const waitToken=Symbol('search-submit');setOperationWaiting(waitToken,true);busy(button,true);try{await startTask({kind:'search',pattern:byId('keyword-pattern').value.trim(),target:state.interpreter});}catch(error){busy(button,false);notice(error.message,true);}finally{setOperationWaiting(waitToken,false);}});
byId('search-filter').addEventListener('input',()=>memberList(byId('search-members'),state.search,entry=>docView(byId('search-documentation'),entry.name,entry.doc,entry.args,[entry.library],entry.doc_html),byId('search-filter').value,true));
function robotLibraries(data){
	if(!data)return [];
	const standard=data.standard_libraries||[];
	return [...standard.map(name=>[name,null]),...data.robot.filter(([name])=>!standard.includes(name))];
}
function environmentEntries(data,query='',type='all'){
	if(!data)return [];
	const needle=query.trim().toLowerCase();
	return [...robotLibraries(data).map(([name,count])=>({name,count,type:'robot'})),...data.python.map(([name,count])=>({name,count,type:'python'}))]
		.filter(entry=>(type==='all'||entry.type===type)&&entry.name.toLowerCase().includes(needle))
		.sort((left,right)=>left.name.localeCompare(right.name,undefined,{sensitivity:'base'}));
}
function renderEnvironmentRows(){
	const entries=environmentEntries(state.environment,byId('environment-filter').value,byId('environment-type').value);
	const body=byId('environment-rows');body.replaceChildren();
	byId('environment-count').textContent=entries.length+' / '+(state.environment?robotLibraries(state.environment).length+state.environment.python.length:0);
	for(const entry of entries){
		const row=body.insertRow();row.insertCell().textContent=entry.name;row.insertCell().textContent=entry.type==='robot'?'Robot Framework':'Python';
		row.insertCell().textContent=entry.type==='robot'?(entry.count??'—'):'—';row.insertCell().textContent=entry.type==='python'?entry.count:'—';
		const button=document.createElement('button');button.type='button';button.className='icon-button';button.title='Explore '+entry.name;button.setAttribute('aria-label',button.title);
		const icon=document.createElement('i');icon.dataset.lucide='book-open';button.append(icon);
		button.addEventListener('click',()=>{changePage('libraries');byId('library-language').value=entry.type;updateMemberLabels();byId('library-name').value=entry.name;byId('library-form').requestSubmit();});
		row.insertCell().append(button);
	}
	if(!entries.length){const cell=body.insertRow().insertCell();cell.colSpan=5;cell.className='empty-list';cell.textContent='No matching libraries or modules.';}
	icons();
}
function renderEnvironmentPackages(){
	const packages=state.environment?.packages||[];
	const needle=byId('environment-package-filter').value.trim().toLowerCase();
	const filtered=packages.filter(item=>item.name.toLowerCase().includes(needle)||item.version.toLowerCase().includes(needle));
	const body=byId('environment-package-rows');body.replaceChildren();
	byId('environment-package-count').textContent=filtered.length+' / '+packages.length;
	for(const item of filtered){
		const row=body.insertRow();
		const name=document.createElement('button');name.type='button';name.className='environment-package-name';name.textContent=item.name;name.setAttribute('aria-label','Show details for '+item.name);
		name.addEventListener('click',()=>showEnvironmentPackage(item.name));row.insertCell().append(name);row.insertCell().textContent=item.version||'—';
	}
	if(!filtered.length){const cell=body.insertRow().insertCell();cell.colSpan=2;cell.className='empty-list';cell.textContent='No matching packages.';}
}
byId('environment-package-filter').addEventListener('input',renderEnvironmentPackages);
async function showEnvironmentPackage(name){
	const request=++state.environmentPackageRequest;
	const dialog=byId('environment-package-dialog');const panel=byId('environment-package-detail');
	byId('environment-package-title').textContent='Package details';byId('environment-package-version').textContent='';panel.textContent='Loading package details...';
	if(!dialog.open)dialog.showModal();
	try{
		const details=await api('/api/environment/packages/'+encodeURIComponent(name)+'?target='+encodeURIComponent(state.interpreter));
		if(request!==state.environmentPackageRequest)return;
		byId('environment-package-title').textContent=details.name;byId('environment-package-version').textContent=details.version;panel.replaceChildren();
		const copy=document.createElement('button');copy.type='button';copy.className='icon-button';copy.title='Copy install requirement';copy.setAttribute('aria-label',copy.title);
		const icon=document.createElement('i');icon.dataset.lucide='copy';copy.append(icon);
		copy.addEventListener('click',async()=>{try{await navigator.clipboard.writeText(details.name+'=='+details.version);notice('Copied '+details.name+'=='+details.version);}catch(error){notice('Could not access the clipboard.',true);}});
		const actions=document.createElement('div');actions.className='section-heading';actions.append(copy);panel.append(actions);
		if(details.summary){const summary=document.createElement('p');summary.className='package-detail-summary';summary.textContent=details.summary;panel.append(summary);}
		const metadata=document.createElement('dl');metadata.className='package-detail-meta';
		const appendSafeLink=(container,url,label)=>{
			try{const parsed=new URL(url);if(!['http:','https:'].includes(parsed.protocol))throw new Error('Unsupported link');const link=document.createElement('a');link.href=parsed.href;link.target='_blank';link.rel='noopener noreferrer';link.textContent=label;container.append(link);}
			catch{container.textContent=label+(label===url?'':': '+url);}
		};
		const addMetadata=(label,value)=>{
			if(!value)return;
			const row=document.createElement('div');const term=document.createElement('dt');term.textContent=label;const description=document.createElement('dd');
			if(label==='Homepage')appendSafeLink(description,value,value);else description.textContent=value;
			row.append(term,description);metadata.append(row);
		};
		addMetadata('Author',details.author+(details.author_email?' <'+details.author_email+'>':''));
		addMetadata('License',details.license);addMetadata('Homepage',details.homepage);addMetadata('Python requirement',details.requires_python);
		addMetadata('Install location',details.location);addMetadata('Import modules',details.modules.join(', '));addMetadata('Installer',details.installer);
		panel.append(metadata);
		if(details.project_urls.length){
			const section=document.createElement('section');section.className='package-detail-section';const heading=document.createElement('h3');heading.textContent='Project links';section.append(heading);
			const list=document.createElement('ul');list.className='package-detail-list';
			for(const entry of details.project_urls){const separator=entry.indexOf(',');const label=separator<0?'Project':entry.slice(0,separator).trim();const url=separator<0?entry.trim():entry.slice(separator+1).trim();const item=document.createElement('li');appendSafeLink(item,url,label);list.append(item);}
			section.append(list);panel.append(section);
		}
		const addPackageList=(label,values)=>{
			if(!values.length)return;
			const section=document.createElement('section');section.className='package-detail-section';const detailsList=document.createElement('details');const summary=document.createElement('summary');summary.textContent=label+' ('+values.length+')';detailsList.append(summary);
			const list=document.createElement('ul');list.className='package-detail-list';for(const value of values){const item=document.createElement('li');item.textContent=value;list.append(item);}detailsList.append(list);section.append(detailsList);panel.append(section);
		};
		addPackageList('Requires',details.requires);addPackageList('Required by',details.required_by);icons();
	}catch(error){
		if(request!==state.environmentPackageRequest)return;
		const item=state.environment?.packages.find(entry=>entry.name===name);
		panel.textContent=error.message==='Not Found'&&item
			?`${item.name} ${item.version}. Restart RF Explorer and scan the environment again to load full package details.`
			:error.message;
	}
}
byId('close-environment-package').addEventListener('click',()=>byId('environment-package-dialog').close());
function renderEnvironment(data){
	state.environment=data;state.environmentUpdated=Date.now();
	byId('environment-info').hidden=false;byId('environment-info').textContent=`Python ${data.python_version} | ${robotLibraries(data).length} Robot libraries | ${data.packages.length} packages | ${data.interpreter}`;
	byId('connection-state').textContent='Python '+data.python_version+' | '+robotLibraries(data).length+' Robot libraries';
	byId('environment-results').hidden=false;byId('environment-status').textContent='Last scan: '+new Date(state.environmentUpdated).toLocaleTimeString();
	byId('environment-python').textContent=data.python_version;byId('environment-robot').textContent=data.robot_version||'—';byId('environment-interpreter').textContent=data.interpreter;
	byId('environment-hostname').textContent=data.hostname||'—';
	byId('environment-os').textContent=data.operating_system||'—';
	const stats=byId('environment-stats');stats.replaceChildren();
	for(const [label,value] of [['Robot libraries',robotLibraries(data).length],['Python modules',data.python.length],['Available keywords',data.robot.reduce((total,entry)=>total+entry[1],0)],['Installed packages',data.packages.length]]){const stat=document.createElement('div');stat.className='stat';const number=document.createElement('strong');number.textContent=value;const caption=document.createElement('span');caption.textContent=label;stat.append(number,caption);stats.append(stat);}
	updateLibrarySuggestions();
	renderEnvironmentRows();renderEnvironmentPackages();if(state.page==='environment')notice('Environment scan completed.');
}
function finishEnvironmentScan(){state.environmentLoading=false;updateWaitCursor();busy(byId('environment-button'),false);byId('environment-button').querySelector('span').textContent='Scan environment';}
function beginEnvironmentScan(){
	state.environmentLoading=true;updateWaitCursor();busy(byId('environment-button'),true);byId('environment-button').querySelector('span').textContent='Scanning...';byId('environment-status').textContent='Scanning environment...';
}
function showEnvironmentScanError(message){
	finishEnvironmentScan();
	byId('environment-status').textContent=message;
	if(state.page==='environment')notice(message,true);
}
async function scanEnvironment({background=false}={}){
	if(state.environmentLoading)return;
	const target=state.interpreter;
	beginEnvironmentScan();
	try{await startTask({kind:'environment',target},{background});}catch(error){if(target===state.interpreter)showEnvironmentScanError(error.message);}
}
byId('environment-filter').addEventListener('input',renderEnvironmentRows);
byId('environment-type').addEventListener('change',renderEnvironmentRows);
byId('environment-button').addEventListener('click',()=>{changePage('environment');scanEnvironment();});
function recentInterpreters(){try{return JSON.parse(localStorage.getItem('rf-interpreters-recent')||'[]');}catch{return [];}}
function interpreterLabel(item){return `${item.name} \u2014 Python ${item.python_version}${item.robot_version?' \u00b7 Robot '+item.robot_version:' \u00b7 no Robot'} (${item.kind})`;}
function renderEnvironmentPreview(){
	if(state.environment||state.environmentLoading)return;
	const item=[...state.interpreters,...recentInterpreters()].find(entry=>(entry.server?'':entry.path)===state.interpreter);
	if(!item?.python_version||item.python_version==='?')return;
	const name=item.server?'base':item.name;
	const robot=item.robot_version?'Robot '+item.robot_version:'Robot Framework not detected';
	byId('environment-status').textContent=`${name}: Python ${item.python_version} | ${robot}. Detailed scan not run.`;
}
function renderInterpreters(){
	const select=byId('interpreter-select');select.replaceChildren();
	const detected=document.createElement('optgroup');detected.label='Detected interpreters';
	const known=new Map();
	for(const item of [...state.interpreters,...recentInterpreters()]){const value=item.server?'':item.path;if(!known.has(value))known.set(value,item);}
	if(!known.has(''))known.set('',{path:'',name:'Server interpreter',kind:'server',server:true,python_version:'',robot_version:null});
	if(!known.has(state.interpreter))known.set(state.interpreter,{path:state.interpreter,name:state.interpreter,kind:'custom',python_version:'?',robot_version:null});
	for(const [value,item] of known){const option=document.createElement('option');option.value=value;option.textContent=item.python_version?interpreterLabel(item):item.name;option.title=item.path||'Server interpreter';detected.append(option);}
	select.append(detected);
	const manual=document.createElement('optgroup');manual.label='Manual entry';
	const custom=document.createElement('option');custom.value=CUSTOM_INTERPRETER;custom.textContent='Enter interpreter path...';manual.append(custom);select.append(manual);
	select.value=state.interpreter;select.title=select.selectedOptions[0]?.title||'';
	const paths=byId('interpreter-paths');paths.replaceChildren();
	for(const item of known.values()){if(!item.path)continue;const option=document.createElement('option');option.value=item.path;option.label=item.name;paths.append(option);}
}
const CUSTOM_INTERPRETER='__custom__';
async function loadInterpreters(refresh=false){
	const button=byId('interpreter-refresh');busy(button,true);
	try{state.interpreters=(await api('/api/interpreters'+(refresh?'?refresh=true':''))).interpreters;renderInterpreters();renderEnvironmentPreview();if(refresh)notice(state.interpreters.length+' Python interpreters detected.');}
	catch(error){notice(error.message,true);}
	finally{busy(button,false);}
}
function selectInterpreter(value){
	if(value===state.interpreter){renderInterpreters();return;}
	state.interpreter=value;localStorage.setItem('rf-interpreter',value);renderInterpreters();
	state.latest.environment=null;finishEnvironmentScan();
	state.environment=null;byId('environment-results').hidden=true;byId('environment-info').hidden=true;byId('environment-status').textContent='No environment scan yet.';updateLibrarySuggestions();renderEnvironmentPreview();
	notice('Python interpreter: '+byId('interpreter-select').selectedOptions[0].textContent);
	restoreEnvironmentCache();
}
byId('interpreter-select').addEventListener('change',event=>{
	if(event.target.value!==CUSTOM_INTERPRETER){selectInterpreter(event.target.value);return;}
	event.target.value=state.interpreter;byId('interpreter-error').hidden=true;byId('interpreter-path').value='';byId('interpreter-dialog').showModal();byId('interpreter-path').focus();
});
byId('interpreter-refresh').addEventListener('click',()=>loadInterpreters(true));
byId('close-interpreter').addEventListener('click',()=>byId('interpreter-dialog').close());
byId('interpreter-browse').addEventListener('click',async()=>{state.directoryTarget='interpreter-path';try{await browse(byId('interpreter-path').value.trim()||null).catch(()=>browse(null));byId('directory-dialog').showModal();}catch(error){notice(error.message,true);}});
byId('interpreter-form').addEventListener('submit',async event=>{
	event.preventDefault();const button=byId('interpreter-use');const error=byId('interpreter-error');error.hidden=true;busy(button,true);
	try{
		const item=await api('/api/interpreters/inspect?path='+encodeURIComponent(byId('interpreter-path').value.trim()));
		if(!item.server)localStorage.setItem('rf-interpreters-recent',JSON.stringify([item,...recentInterpreters().filter(entry=>entry.path!==item.path)].slice(0,5)));
		byId('interpreter-dialog').close();selectInterpreter(item.server?'':item.path);
	}catch(failure){error.textContent=failure.message;error.hidden=false;}
	finally{busy(button,false);}
});
document.querySelectorAll('input[required]').forEach(input=>{
	input.addEventListener('invalid',()=>{
		if(input.validity.valueMissing)input.setCustomValidity('Please fill out this field.');
	});
	input.addEventListener('input',()=>input.setCustomValidity(''));
});
renderInterpreters();loadInterpreters();restoreEnvironmentCache({autoScan:true});
icons();