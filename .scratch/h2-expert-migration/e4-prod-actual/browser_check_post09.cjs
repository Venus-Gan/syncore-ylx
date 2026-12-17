const { chromium } = require('/home/system/DSHProjet/syncore-ylx/app/frontend/node_modules/@playwright/test');
const fs = require('fs'); const path = require('path');
(async () => {
  const root='/home/system/DSHProjet/syncore-ylx'; const out=path.join(root,'.scratch/h2-expert-migration/e4-prod-actual');
  const base='http://127.0.0.1:8765'; const token=fs.readFileSync('/home/system/.syncore-ylx/local-api-token','ascii').trim();
  const boot=await (await fetch(base+'/api/workbench/bootstrap',{headers:{'x-syncore-token':token}})).json();
  const title=boot.conversations.find(c=>c.id==='a52e9072b74c4366b5c9194d8a5132d8').title;
  const requests=[],responses=[],consoleErrors=[]; const browser=await chromium.launch({headless:true});
  const page=await (await browser.newContext({viewport:{width:1440,height:1000}})).newPage();
  page.on('request',r=>requests.push(new URL(r.url()).pathname));
  page.on('response',r=>{const u=new URL(r.url()); if(u.pathname.startsWith('/api/')) responses.push({path:u.pathname,status:r.status()});});
  page.on('console',m=>{if(m.type()==='error') consoleErrors.push(m.text());});
  const result={base_url:base,title,checks:{},requests,apiResponses:responses,consoleErrors};
  try {
    await page.goto(base,{waitUntil:'networkidle',timeout:60000});
    await page.getByLabel('会话消息').waitFor({timeout:30000});
    const visible=await page.getByText('你好啊，你有什么功能',{exact:true}).first().isVisible().catch(()=>false);
    if(!visible){await page.locator('strong[title="'+title.replace(/"/g,'\\"')+'"]').first().click(); await page.getByLabel('会话消息').waitFor({timeout:30000});}
    await page.getByText('你好啊，你有什么功能',{exact:true}).first().waitFor({timeout:30000});
    await page.waitForTimeout(1000);
    await page.screenshot({path:path.join(out,'browser-post09.png'),fullPage:true});
    result.checks.workspace_history_visible=true;
    result.checks.workspace_messages=await page.getByLabel('会话消息').innerText();
    result.checks.profiles_request_absent=!requests.some(x=>x.includes('/profiles'));
    result.checks.experts_request_ok=responses.some(x=>x.path.endsWith('/experts')&&x.status===200);
    result.checks.bootstrap_200=responses.some(x=>x.path.endsWith('/bootstrap')&&x.status===200);
    result.checks.no_console_errors=consoleErrors.length===0;
    if(!Object.values(result.checks).filter(v=>typeof v==='boolean').every(Boolean)) throw new Error('boolean checks failed '+JSON.stringify(result.checks));
  } catch(e){result.error=e&&e.stack?e.stack:String(e); try{await page.screenshot({path:path.join(out,'browser-post09-failure.png'),fullPage:true});}catch{} throw e;}
  finally{result.requests=Array.from(new Set(requests)).sort(); fs.writeFileSync(path.join(out,'browser-post09-evidence.json'),JSON.stringify(result,null,2)); await browser.close();}
  console.log(JSON.stringify({checks:result.checks,requests:result.requests,apiResponses:responses},null,2));
})();
