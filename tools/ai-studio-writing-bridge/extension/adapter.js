// Injected only in the user-selected AI Studio or Gemini tab. No external communication.
(() => {
 if(globalThis.__writingBridgeAdapter) return;
 globalThis.__writingBridgeAdapter=true;
 let provider='ai-studio';
 const gemini=()=>provider!=='ai-studio';
 const visible=e=>!!(e.getClientRects().length && getComputedStyle(e).visibility!=='hidden' && getComputedStyle(e).display!=='none');
 function all(sel, root=document){const found=[...root.querySelectorAll(sel)];for(const el of root.querySelectorAll('*'))if(el.shadowRoot)found.push(...all(sel,el.shadowRoot));return found;}
 function labels(e){return [e.getAttribute('aria-label'),e.getAttribute('title'),e.getAttribute('mattooltip'),e.getAttribute('data-tooltip'),e.innerText].filter(Boolean).map(x=>x.trim().replace(/\s+/g,' '));}
 function label(e){return labels(e)[0]||'';}
 function matches(e,re){return labels(e).some(t=>re.test(t));}
 const sendRE=/^(run( prompt)?|send( message| prompt)?|submit( prompt)?|start task|実行|送信|タスクを開始)(?:\s*[(（]?(?:ctrl|cmd|⌘|control|shift|alt).*?[)）]?)?$/i;
 const geminiSendRE=/^(?:send(?: (?:message|prompt|task))?|submit(?: (?:message|prompt|task))?|start (?:a |the )?task|(?:プロンプト|メッセージ|タスク)を送信(?:する)?|送信(?:する)?|タスクを(?:開始|実行)(?:する)?)(?:\s*[(（](?:ctrl|cmd|⌘|control|shift|alt).*?[)）])?$/i;
 const isSend=e=>matches(e,gemini()?geminiSendRE:sendRE);
 const geminiMarker='button.send-button,button[data-testid="send-button"],button[data-test-id="send-button"]';
 // A dedicated semantic send marker is usable only with a known send label or an icon-only label. Never treat arbitrary arrow/microphone buttons as Send.
 const dedicatedGemini=e=>e.matches(geminiMarker)&&(isSend(e)||labels(e).every(t=>/^(?:send|arrow_upward|arrow_upward_alt|↑)$/i.test(t)));
 const enabled=e=>!e.disabled&&e.getAttribute('aria-disabled')!=='true';
 function parent(e){return e.parentElement||e.getRootNode()?.host||null;}
 function ancestors(e){const a=[];for(let x=e;x&&x!==document.body&&x!==document.documentElement;x=parent(x))a.push(x);return a;}
 function unique(nodes){return [...new Set(nodes)].filter(e=>!nodes.some(o=>o!==e&&e.contains(o)));}
 function controls(root){return unique(all('button,[role="button"]',root).filter(e=>visible(e)&&(isSend(e)||(gemini()&&dedicatedGemini(e)))));}
 function preferred(root){if(!gemini())return unique(all('ms-run-button button, button.run-button, ms-run-button [role="button"]',root).filter(e=>visible(e)&&!matches(e,/stop|cancel|停止|中止/i)));return unique(all(geminiMarker,root).filter(e=>visible(e)&&dedicatedGemini(e)));}
 function locate(){const e=input();const chain=ancestors(e).slice(1);const known=chain.filter(x=>!gemini()?x.matches('ms-prompt-box,ms-prompt-input-wrapper,ms-prompt-input'):x.matches('input-area-v2,input-area,chat-input,chat-input-area,form,.input-area-container,.input-area'));
  for(const root of known){const a=preferred(root);if(a.length===1){if(gemini()&&controls(root).length!==1)throw Error('送信候補が複数あります（Gemini入力領域）');const outer=known.filter(x=>x.contains(a[0])&&preferred(x).length===1).at(-1)||root;if(gemini()&&controls(outer).length!==1)throw Error('送信候補が複数あります（Gemini入力領域）');return {e,root:outer,send:a[0],method:'composer-specific'};}if(a.length>1)throw Error('送信候補が複数あります（専用コンポーネント）');}
  for(const root of known){const a=controls(root);if(a.length===1)return {e,root,send:a[0],method:'composer-label'};if(a.length>1)throw Error('送信候補が複数あります（入力領域）');}
  for(const root of chain){if(root.matches('main,[role="main"],app-root,ms-app,gemini-app'))break;const a=controls(root);if(a.length===1)return {e,root,send:a[0],method:'nearest-composer'};if(a.length>1)throw Error('送信候補が複数あります（近接領域）');}
  throw Error('入力欄の近くに送信ボタンを識別できません。ログイン・画面表示・診断を確認してください。');}
 
 function input(){let a=all('textarea,[contenteditable="true"][role="textbox"],[contenteditable="true"]').filter(e=>visible(e)&&!e.disabled&&!e.readOnly);a=a.filter(e=>!a.some(other=>other!==e&&e.contains(other)));const scoped=a.filter(e=>ancestors(e).some(x=>!gemini()?x.matches('ms-prompt-box,ms-prompt-input-wrapper,ms-prompt-input'):x.matches('input-area-v2,input-area,chat-input,chat-input-area,.input-area-container,.input-area')));if(scoped.length)a=scoped;const named=a.filter(e=>/prompt|message|ask gemini|describe a task|enter a prompt|プロンプト|メッセージ|gemini に|タスクを/i.test([e.getAttribute('aria-label'),e.getAttribute('placeholder'),e.getAttribute('data-placeholder')].join(' ')));a=named.length?named:a;if(a.length!==1)throw Error('入力欄が一意に特定できません。手動入力してください。');return a[0];}
 function textOf(e){return e.tagName==='TEXTAREA'?e.value:e.innerText;}
 function geminiRoot(e){return ancestors(e).slice(1).filter(x=>x.matches('input-area-v2,input-area,chat-input,chat-input-area,.input-area-container,.input-area,form')).at(-1);}
 function existingAttachments(e,root){return all('input[type="file"]').some(f=>f.files?.length)||all('[aria-label],[title],[mattooltip]',root).some(x=>visible(x)&&/remove (?:attachment|file)|delete (?:attachment|file)|(?:添付|ファイル).*削除|削除.*(?:添付|ファイル)/i.test(labels(x).join(' ')))||all('file-chip,attachment-chip,uploaded-file,file-preview,attachment-preview,mat-chip,mat-chip-row,[data-attachment-id],[data-file-id],.file-chip,.attachment-chip,.uploaded-file,.file-preview,.attachment-preview,.ql-mention,.inline-chip',root).some(visible)||all('img,video,audio,iframe,object,embed,[contenteditable="false"],a',e).length>0;}
 function draftSnapshot(){if(!gemini())throw Error('Draft replacement is Gemini-only');if(blocked()||busy())throw Error('Geminiに確認要求または実行中の処理があります');const e=input(),root=geminiRoot(e);if(!root)throw Error('Gemini入力領域を一意に確認できません');if(existingAttachments(e,root))throw Error('既存の添付・リンク・埋め込みがあるため停止。手動で確認してください');const text=textOf(e);if(text.trim()&&e.tagName!=='TEXTAREA'&&all('*',e).some(x=>!['P','DIV','BR','SPAN'].includes(x.tagName)||x.hasAttribute('style')||x.hasAttribute('class')))throw Error('書式付きの既存原稿があるため停止。手動で確認してください');return {draft:text.trim()?text:'',hasDraft:!!text.trim()};}
 function clearDraft(m){const snap=draftSnapshot();if(!snap.hasDraft)return {cleared:false};if(typeof m.expected!=='string'||snap.draft!==m.expected)throw Error('退避後に入力が変わったため停止');const e=input();e.focus();if(e.tagName==='TEXTAREA'){Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(e,'');e.dispatchEvent(new Event('input',{bubbles:true,composed:true}));}else{const range=document.createRange();range.selectNodeContents(e);const selection=window.getSelection();selection.removeAllRanges();selection.addRange(range);if(!document.execCommand('delete',false,null)&&textOf(e).trim())throw Error('既存原稿のクリア操作に失敗しました');selection.removeAllRanges();}if(draftSnapshot().hasDraft)throw Error('入力欄のクリアを確認できません');return {cleared:true};}

 function body(){return document.body.innerText;}
 function busy(){return all('button,[role="button"]').some(e=>visible(e)&&/^(stop( generating| response| generation| task)?|cancel task|生成を停止|タスクを停止|停止|タスクをキャンセル)$/i.test(label(e)))||(gemini()&&all('[role="progressbar"],[aria-busy="true"]').some(visible));}
 function buttons(){const b=locate().send;return enabled(b)?[b]:[];}
 function accepts(f,files){const rules=(f.getAttribute('accept')||'').toLowerCase().split(',').map(x=>x.trim()).filter(Boolean);return (!f.disabled&&(files.length<=1||f.multiple)&&files.every(x=>!rules.length||rules.some(r=>r==='*/*'||(r.startsWith('.')?x.name.toLowerCase().endsWith(r):r.endsWith('/*')?x.mime.toLowerCase().startsWith(r.slice(0,-1)):x.mime.toLowerCase()===r))));}
 function geminiUploadButton(e){const area=ancestors(e).find(x=>x.matches('input-area-v2'))||geminiRoot(e);const buttons=area?all('button,[role="button"]',area).filter(x=>visible(x)&&enabled(x)&&matches(x,/^(アップロードとツール|upload and tools|uploads and tools)$/i)):[];if(buttons.length!==1)throw Error('Geminiのアップロードボタンを一意に確認できません');return buttons[0];}
 function geminiScopedInputs(e,files,extraRoot=null){const root=geminiRoot(e);if(!root)throw Error('Geminiの添付対象入力領域が不明です');const scoped=[...new Set([...all('input[type="file"]',root),...(extraRoot?all('input[type="file"]',extraRoot):[])])].filter(f=>!f.disabled);return {scoped,usable:scoped.filter(f=>accepts(f,files))};}
 // Only an explicitly associated, visible local-file-upload control may disambiguate multiple file inputs.
 const localUploadRE=/^(?:ファイルをアップロード|ファイルのアップロード|upload files?|upload a file)$/i;
 function linkedLocalUpload(usable){const items=unique(all('button,[role="button"],[role="menuitem"],label').filter(x=>visible(x)&&enabled(x)&&matches(x,localUploadRE)));if(items.length!==1)return null;const item=items[0],linked=new Set();if(item.tagName==='LABEL'&&item.control)linked.add(item.control);for(const k of ['aria-controls','aria-owns'])for(const id of (item.getAttribute(k)||'').split(/\s+/).filter(Boolean)){const target=document.getElementById(id);if(target?.matches('input[type="file"]'))linked.add(target);}for(const f of all('input[type="file"]',item))linked.add(f);return linked.size===1&&usable.includes([...linked][0])?[...linked][0]:null;}
 async function geminiAttachmentTarget(e,files){let {scoped,usable}=geminiScopedInputs(e,files);if(usable.length===1)return {method:'gemini-scoped-input',target:usable[0]};
  // Open only the upload/tools menu. Never select Drive, Photos or unrelated controls.
  const button=geminiUploadButton(e);if(button.getAttribute('aria-expanded')!=='true')button.click();
  for(let i=0;i<12;i++){await new Promise(r=>setTimeout(r,200));if(blocked())throw Error('Geminiに確認要求があります');const editor=input();const menuId=button.getAttribute('aria-controls')||button.getAttribute('aria-owns');const menu=menuId?document.getElementById(menuId):null;({scoped,usable}=geminiScopedInputs(editor,files,menu&&visible(menu)&&menu.getAttribute('role')==='menu'?menu:null));const linked=linkedLocalUpload(usable);if(linked)return {method:'gemini-linked-local-upload',target:linked};if(usable.length===1)return {method:'gemini-upload-menu-input',target:usable[0]};}
  return {method:'gemini-manual-upload',target:null,reason:'ファイル入力を一意に特定できません（有効'+scoped.length+' / 適合'+usable.length+'）。Geminiの「ファイルをアップロード」から指定ファイルを選択してください。'};
 }
 async function stage(m){
  if(busy())throw Error('生成中です。');const e=input();if(textOf(e).trim())throw Error('入力欄が空ではありません。専用の新規チャットを使用してください。');let attachmentMethod='none',attachmentReason='';
  if(m.files.length){
   let dest;if(gemini()){if(existingAttachments(e,geminiRoot(e)||document))throw Error('既存の添付があるため停止');dest=await geminiAttachmentTarget(e,m.files);}else{const fs=all('input[type="file"]').filter(f=>!f.disabled);if(fs.length!==1)throw Error('ファイル入力欄が一意ではありません。AI Studioで添付を手動操作してください。');dest={method:'studio-file-input',target:fs[0]};}
   attachmentMethod=dest.method;attachmentReason=dest.reason||'';const f=dest.target;if(f){if(f.files?.length)throw Error('既存の添付があるため停止');if(m.files.length>1&&!f.multiple)throw Error('複数ファイル入力に対応していません。手動添付してください。');
   const dt=new DataTransfer();for(const item of m.files){const raw=atob(item.base64);const b=Uint8Array.from(raw,c=>c.charCodeAt(0));dt.items.add(new File([b],item.name,{type:item.mime}));}
   f.files=dt.files;f.dispatchEvent(new Event('input',{bubbles:true}));f.dispatchEvent(new Event('change',{bubbles:true}));}
  }
  // Avoid setting the prompt if upload replaced the composer. Never click Send here.
  const target=input();if(textOf(target).trim())throw Error('添付後の入力欄が空ではありません');target.focus();
  if(target.tagName==='TEXTAREA'){Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(target,m.prompt);target.dispatchEvent(new Event('input',{bubbles:true,composed:true}));}
  else {target.textContent=m.prompt;target.dispatchEvent(new InputEvent('input',{bubbles:true,composed:true,inputType:'insertText',data:m.prompt}));}
  if(textOf(target).trim()!==m.prompt.trim())throw Error('入力内容が一致しません。手動で確認してください。');return {attachmentMethod,attachmentReason,manualAttachment:attachmentMethod==='gemini-manual-upload',message:attachmentMethod==='gemini-manual-upload'?'Geminiのファイル選択を手動で行ってください。まだ送信しません。':'入力操作完了。添付の表示・アップロード完了を対象画面で確認してください。'};
 }
 function composer(){return locate().root;}
 const modeRE={chat:/^(chat|チャット)(?: mode| モード)?$/i,task:/^(task|tasks|タスク)(?: mode| モード)?$/i};
 function modes(){const e=input();for(const root of ancestors(e).slice(1)){if(root.matches('main,[role="main"],app-root,gemini-app'))break;const nodes=unique(all('button,[role="button"],[role="tab"],[role="radio"]',root).filter(visible));const chat=nodes.filter(x=>matches(x,modeRE.chat)),task=nodes.filter(x=>matches(x,modeRE.task));if(chat.length&&task.length){if(chat.length!==1||task.length!==1)throw Error('Chat/Task切替候補が複数あります');return {chat:chat[0],task:task[0]};}}throw Error('入力欄付近にChat/Task切替が見つかりません。Gemini側のTask提供状況・設定を確認してください。');}
 function activeMode(e){return ['aria-selected','aria-pressed','aria-checked'].some(k=>e.getAttribute(k)==='true')||['active','selected','checked','on'].includes(e.getAttribute('data-state'))||e.getAttribute('aria-current')==='true'||e.classList.contains('selected')||e.classList.contains('active')||e.classList.contains('mat-button-toggle-checked');}
 function checkMode(){if(!gemini())return;const {chat,task}=modes();const expected=provider==='gemini-task'?task:chat,other=expected===task?chat:task;if(!activeMode(expected)||activeMode(other))throw Error('Geminiの'+(expected===task?'Task':'Chat')+'選択状態を確認できません。対象タブを確認してください。');}
 async function selectMode(){if(!gemini())return {ready:true};if(blocked()||busy())throw Error('Geminiに確認要求または実行中の処理があります');if(textOf(input()).trim())throw Error('入力欄に原稿が残っています');const {chat,task}=modes();const target=provider==='gemini-task'?task:chat;if(!activeMode(target)){if(!enabled(target))throw Error('希望するモードが無効です');target.click();}let last;for(let i=0;i<20;i++){await new Promise(r=>setTimeout(r,250));try{if(blocked())throw Error('Geminiに確認要求があります');checkMode();return {ready:true};}catch(e){last=e;}}throw last;}
 function diagnose(){const result={provider,visibleInputs:all('textarea,[contenteditable="true"]').filter(visible).length,studioRunControls:gemini()?0:all('ms-run-button button,button.run-button').filter(visible).length};try{const c=locate();result.composer=c.method;result.sendEnabled=enabled(c.send);}catch(e){result.composerError=e.message;}if(gemini()){result.busy=busy();result.blocked=blocked();result.fileInputs=all('input[type="file"]').filter(x=>!x.disabled).length;try{const e=input(),root=geminiRoot(e);result.composerFileInputs=root?all('input[type="file"]',root).filter(x=>!x.disabled).length:0;const c=ancestors(e).find(x=>x.matches('input-container'));result.dropIndicators=c?all('file-drop-indicator',c).length:0;}catch{} try{const e=input();const scope=ancestors(e).slice(1).filter(x=>x.matches('input-area-v2,input-area,chat-input,chat-input-area,.input-area-container,.input-area,form')).at(-1);if(scope){const candidates=unique(all('button,[role="button"]',scope).filter(visible));result.composerControls=candidates.length;result.knownSendLabels=candidates.filter(isSend).length;result.semanticSendMarkers=candidates.filter(x=>x.matches(geminiMarker)).length;result.enabledSendCandidates=controls(scope).filter(enabled).length;}}catch{}try{const m=modes();result.chatSelected=activeMode(m.chat);result.taskSelected=activeMode(m.task);}catch(e){result.modeError=e.message;}}return {diagnostic:result};}
 function blocked(){const alerts=all('[role="alert"],[role="alertdialog"],[role="dialog"]').filter(visible).flatMap(labels).join(' ');return /rate.limit|quota|too many requests|sign.in|log.in|captcha|verify|failed|error|利用制限|ログイン|認証|エラー|失敗|上限|permission|approval|take over|confirm|確認|許可|引き継/i.test(alerts)||(gemini()&&all('button,[role="button"]').some(e=>visible(e)&&/^(take over( task)?|grant access|allow access|confirm action|操作を引き継ぐ|アクセスを許可|操作を確認)$/i.test(label(e))));}
 function ready(m){checkMode();if(blocked())throw Error('認証・制限・エラーの可能性');if(busy())return {pending:true,reason:'生成中またはページが処理中と判定'};const e=input();if(textOf(e).trim()!==m.prompt.trim())throw Error('Composer content changed');let loc;try{loc=locate();}catch(err){if(gemini()&&err.message.startsWith('入力欄の近くに送信ボタンを識別できません'))return {pending:true,reason:'入力欄付近で送信ボタンを特定できない'};throw err;}const root=loc.root;if(textOf(e).trim()!==m.prompt.trim())throw Error('Composer content changed');const progress=all('[role="progressbar"],progress,[aria-busy="true"],mat-spinner,mat-progress-spinner',root).some(visible);if(progress||/uploading|processing file|アップロード中|ファイルを処理中/i.test(root.innerText))return {pending:true,reason:'入力領域に処理中表示あり'};for(const name of m.names){const matches=all('*',root).filter(node=>visible(node)&&(!gemini()||!e.contains(node))&&node.children.length===0&&node.textContent.trim()===name);if(matches.length!==1)return {pending:true,reason:'添付ファイル表示が未確認または重複'};}if(!enabled(loc.send))return {pending:true,reason:'送信ボタンが無効'};return {ready:true};}
 function clean(){checkMode();if(blocked()||busy())throw Error('AI Studio is blocked or busy');const e=input();const root=gemini()?geminiRoot(e):composer();if(!root)throw Error('Gemini入力領域を一意に確認できません');if((gemini()&&existingAttachments(e,root))||textOf(e).trim()||all('input[type="file"]').some(f=>f.files?.length)||all('[aria-label],[title]',root).some(e=>visible(e)&&/remove (attachment|file)|delete attachment|添付.*削除|ファイル.*削除/i.test(label(e))))throw Error('Composer is not empty; clear draft and attachments manually');return {ready:true};}
 async function act(m){provider=m.provider||'ai-studio';if(!['ai-studio','gemini-chat','gemini-task'].includes(provider)||location.origin!==(gemini()?'https://gemini.google.com':'https://aistudio.google.com')||(gemini()&&!/^\/app(?:\/|$)/.test(location.pathname)))throw Error('Unexpected origin or provider');
  if(m.op==='probe')return {ready:true};
  if(m.op==='diagnose')return diagnose();
  if(m.op==='leave-studio-check'){
   if(provider!=='ai-studio'||blocked()||busy())throw Error('AI Studioの確認要求または生成中のため移動しません');
   // Do not discard a draft or an attachment still staged in the composer.
   clean();return {ready:true};
  }
  if(m.op==='studio-fresh-check'){
   if(provider!=='ai-studio'||location.pathname!=='/prompts/new_chat'||location.search||location.hash)throw Error('AI Studioの新規チャットURLではありません');
   const turns=all('ms-chat-turn,ms-prompt-turn,ms-model-response,ms-user-message,ms-chat-message,[data-message-author-role],[data-author-role],assistant-message,user-message');
   if(turns.some(e=>visible(e)&&(e.innerText?.trim()||e.querySelector('img,video,audio,iframe,object,embed'))))throw Error('以前の会話が残っています。新規チャットとして使用しません');
   clean();const e=input();if(existingAttachments(e,composer()))throw Error('AI Studio新規チャットに既存添付があります');return {ready:true};
  }
  if(m.op==='leave-task-check'){
   if(provider!=='gemini-task'||blocked()||busy())throw Error('Taskの確認要求または処理中のため移動しません');
   const editors=all('textarea,[contenteditable="true"],input[type="text"],input:not([type])').filter(e=>visible(e)&&!e.disabled&&!e.readOnly);
   if(editors.length){const snap=draftSnapshot();if(snap.hasDraft)throw Error('未送信原稿が残っています。次のTaskを開始しません');}
   else if(all('input[type="file"]').some(f=>f.files?.length)||all('button,[role="button"]').some(e=>visible(e)&&matches(e,/remove (?:attachment|file)|(?:添付|ファイル).*削除/i)))throw Error('既存の添付があるため移動しません');
   return {ready:true};
  }
  if(m.op==='reset-check'){if(location.pathname!=='/app'||all('model-response,[data-message-author-role="assistant"],[data-author-role="assistant"],assistant-message').some(visible))throw Error('新規Task画面ではありません');const snap=draftSnapshot();if(snap.hasDraft)throw Error('未送信原稿が残っています。次のTaskを開始しません');return {ready:true};}
  if(m.op==='draft-snapshot')return draftSnapshot();
  if(m.op==='clear-draft')return clearDraft(m);
  if(m.op==='select-mode')return selectMode();
  if(m.op==='clean')return clean();
  if(m.op==='ready')return ready(m);
  if(m.op==='stage'){checkMode();if(m.auto)clean();return stage(m);}
  if(m.op==='send'){checkMode();if(blocked())throw Error('認証・確認要求・エラー');
   if(m.auto&&!ready(m).ready)throw Error('添付または入力の準備が未確認');
   if(busy())throw Error('生成中です');if(textOf(input()).trim()!==m.prompt.trim())throw Error('入力が依頼と一致しません。手動送信を使用してください。');
   if(m.names.some(n=>!body().includes(n)))throw Error('添付名が画面上で確認できません。手動で確認してください。');
   const b=buttons();if(b.length!==1)throw Error('送信ボタンが一意に特定できません。手動送信してください。');b[0].click();return {message:'送信ボタンを操作しました。再送信せず結果を確認してください。'};
  }
  if(m.op==='capture'){
   if(m.auto&&blocked())throw Error('AI Studio reports an error or restriction');
   if(busy())return {pending:true};let source=body();if(gemini()){const responses=all('model-response,[data-message-author-role="assistant"],[data-author-role="assistant"],assistant-message').filter(visible);const matches=responses.filter(e=>e.innerText?.split(/\r?\n/).some(l=>l.trim()===m.begin)&&e.innerText?.split(/\r?\n/).some(l=>l.trim()===m.end));if(matches.length!==1)return {pending:true};source=matches[0].innerText;}const lines=source.split(/\r?\n/);const start=[],end=[];lines.forEach((l,i)=>{if(l.trim()===m.begin)start.push(i);if(l.trim()===m.end)end.push(i);});
   if(start.length!==1||end.length!==1||end[0]<=start[0]+1)return {pending:true};return {text:lines.slice(start[0]+1,end[0]).join('\n').trim()};
  }
  throw Error('Unknown operation');
 }
 chrome.runtime.onMessage.addListener((m,s,respond)=>{if(s.id!==chrome.runtime.id||s.url!==chrome.runtime.getURL('dashboard.html'))return false;act(m).then(r=>respond({ok:true,...r}),e=>respond({ok:false,error:String(e.message||e)}));return true;});
})();
