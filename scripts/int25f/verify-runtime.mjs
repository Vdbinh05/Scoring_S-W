import fs from 'node:fs/promises';
import path from 'node:path';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const req = createRequire(path.join(process.env.FE24_WEB_DIR, 'package.json'));
const { chromium, expect } = req('@playwright/test');
const { AxeBuilder } = req('@axe-core/playwright');
const mode = process.argv[2];
const origin = new URL(process.env.FE24_ORIGIN).origin;
assert.equal(new URL(origin).hostname, '127.0.0.1');
const baseHeaders = { 'x-sw-api-profile': 'custom-practice-v1' };
const accounts = JSON.parse((await fs.readFile(process.env.FE24_ACCOUNTS_FILE, 'utf8')).replace(/^\uFEFF/, '')).ephemeral_dev_accounts;
const evidence = JSON.parse(await fs.readFile('browser-18/real-browser-results.json'));
const own = evidence.find(row => row.name === 'real-login-writing-task2-history-owner-isolation').result;
const visualCase = evidence.find(row => row.name === 'real-custom-writing-grounded-visual');
const visual = visualCase.requests.find(row => row.visual_asset_id).visual_asset_id;
const visualAssessment = visualCase.requests.find(row => row.assessment_id).assessment_id;
const audio = evidence.flatMap(row => row.requests).find(row => row.audio_artifact_id).audio_artifact_id;
const browser = await chromium.launch({headless: true});
const results = {};
function wavFile(part) {
  const samples = 16000 * 4;
  const bytes = Buffer.alloc(44 + samples * 2);
  bytes.write('RIFF', 0);
  bytes.writeUInt32LE(bytes.length - 8, 4);
  bytes.write('WAVEfmt ', 8);
  bytes.writeUInt32LE(16, 16);
  bytes.writeUInt16LE(1, 20);
  bytes.writeUInt16LE(1, 22);
  bytes.writeUInt32LE(16000, 24);
  bytes.writeUInt32LE(32000, 28);
  bytes.writeUInt16LE(2, 32);
  bytes.writeUInt16LE(16, 34);
  bytes.write('data', 36);
  bytes.writeUInt32LE(samples * 2, 40);
  for (let i=0;i<samples;i++) bytes.writeInt16LE(Math.round(Math.sin(i*(0.08+part*0.006))*1500), 44+i*2);
  return {name:'synthetic-part-'+part+'.wav',mimeType:'audio/wav',buffer:bytes};
}

async function createContext(account, viewport) {
  const context = await browser.newContext({baseURL: origin, viewport, reducedMotion: 'reduce'});
  const page = await context.newPage();
  page.setDefaultTimeout(12000);
  await page.goto('/login');
  if (account) {
    await page.getByTestId('login-email-input').fill(account.email);
    await page.getByTestId('login-password-input').fill(account.password);
    await page.locator('#auth-invite').fill(account.invitation_code);
    const login = page.waitForResponse(r => r.url() === origin + '/api/v2/auth/login');
    await page.getByTestId('login-submit-button').click();
    assert.equal((await login).status(), 200);
    await page.waitForURL('**/home');
  }
  return {context, page};
}
async function profileGet(context, path, headers = baseHeaders) {
  const r = await context.request.get(path, {headers});
  return {path, status: r.status(), requestId: r.headers()['x-request-id'], body: await r.json()};
}
try {
  if (mode === 'enqueue') {
    const {context, page} = await createContext(accounts[0]);
    await page.goto('/writing/editor?task=task2&module=academic&prompt=wt2-urban-transit-01');
    const submission = page.waitForResponse(r => r.url().endsWith('/api/v2/writing/submissions') && r.request().method() === 'POST');
    const ticket = page.waitForResponse(r => r.url().endsWith('/api/v2/assessments') && r.request().method() === 'POST');
    await page.getByTestId('essay-editor-textarea').fill(
      '[synthetic_input; not an accuracy measurement] If the city maintained public walkways, older residents could reach the railway in more weather conditions. '.repeat(18));
    await page.getByTestId('writing-consent-text-checkbox').check();
    await page.getByTestId('submit-essay-button').click();
    const [s, t] = await Promise.all([submission, ticket]);
    assert.equal(s.status(), 201);
    assert.equal(t.status(), 202);
    const body = await t.json();
    const j = await profileGet(context, '/api/v2/jobs/' + body.job_id);
    assert.equal(j.body.state,'queued');
    results.ticket = { submissionId: body.submission_id, jobId: body.job_id, assessmentId: body.assessment_id,
      submissionRequestId: s.headers()['x-request-id'], assessmentRequestId: t.headers()['x-request-id'],
      jobRequestId: j.requestId, status: j.status, state: j.body.state };
  }
  if (mode === 'recovered') {
    const {context} = await createContext(accounts[0]);
    const {ticket} = JSON.parse(await fs.readFile('runtime-enqueue.json'));
    let job;
    for (let attempt = 0; attempt < 45; attempt++) {
      job = await profileGet(context, '/api/v2/jobs/' + ticket.jobId);
      if (job.body.state === 'succeeded') break;
      await new Promise(resolve => setTimeout(resolve,1000));
    }
    assert.equal(job.body.state, 'succeeded');
    const assessment = await profileGet(context, '/api/v2/assessments/' + ticket.assessmentId);
    assert.equal(assessment.status, 200);
    results.recovery = { ...ticket, state: job.body.state, resultStatus: assessment.status, resultRequestId: assessment.requestId };
  }
  if (['ocrnegative','enqueuebrokenocr','checkbrokenocr'].includes(mode)) {
    const a = await createContext(accounts[0]);
    async function post(context, route, options, status) {
      const me = await profileGet(context, '/api/v2/auth/me');
      assert.equal(me.status, 200);
      const headers = {...baseHeaders, 'x-csrf-token':me.body.csrf_token, 'idempotency-key':crypto.randomUUID()};
      const response = await context.request.post(route, {...options, headers});
      const json = await response.json();
      assert.equal(response.status(), status, route + ': ' + (json.error?.code ?? response.status()));
      return {json, requestId:response.headers()['x-request-id']};
    }
    const body = {
      task:'task1', module:'academic', task_subtype:'academic_visual_report', mode:'daily',
      prompt_title:'City Bicycle Trips',
      prompt:'The bar chart below shows City Bicycle Trips (trips). Summarise the information by selecting and reporting the main features, and make comparisons where relevant.',
      answer:'[synthetic_input; not an accuracy measurement] The chart compares how many bicycle trips were taken in the city. Elm recorded 58 trips, whereas Birch recorded 24 trips. Overall the counts varied substantially across categories. Elm recorded more than twice as many as Birch. These differences can be seen from the height of the bars.',
      stimulus_source:'private_upload', visual_prompt_transcription_confirmed:true,
      consent:{cloud_text:true, cloud_image:false},
    };
    async function enqueue(name, data) {
      const s = await post(a.context, '/api/v2/writing/submissions', {data}, 201);
      const t = await post(a.context, '/api/v2/assessments', {data:{submission_id:s.json.submission_id}}, 202);
      assert.equal(t.json.submission_id, s.json.submission_id);
      return {name, submissionId:s.json.submission_id, assessmentId:t.json.assessment_id, jobId:t.json.job_id,
        submitRequestId:s.requestId, assessRequestId:t.requestId};
    }
    async function readNegative(ticket) {
      let job;
      for (let attempt=0;attempt<40;attempt++) {
        job = await profileGet(a.context, '/api/v2/jobs/' + ticket.jobId);
        if (job.body.state === 'succeeded') break;
        await new Promise(resolve=>setTimeout(resolve, 400));
      }
      assert.equal(job.body.state,'succeeded',ticket.name);
      const ass = await profileGet(a.context,'/api/v2/assessments/' + ticket.assessmentId);
      assert.equal(ass.status,200);
      const grounding=ass.body.visual_grounding;
      assert.equal(grounding.verified_facts_count,0,ticket.name);
      assert.match(grounding.grounding_status,/^(unverified|missing_visual)_incomplete$/);
      assert.equal(ass.body.criteria.find(row=>row.code==='TA').band,null);
      assert.equal(ass.body.overall_estimate,null);
      return {...ticket,grounding,ta:null,overall:null,resultRequestId:ass.requestId};
    }
    if (mode === 'ocrnegative') {
      results.ocrCases = [];
      for (const [label,withTitle] of [['blank',false],['sparse-no-facts',true]]) {
        const encoded = await a.page.evaluate(drawTitle => {
          const canvas=document.createElement('canvas');
          canvas.width=640;
          canvas.height=400;
          const ctx=canvas.getContext('2d');
          ctx.fillStyle='#ffffff';
          ctx.fillRect(0,0,640,400);
          if(drawTitle) {
            ctx.fillStyle='#000000';
            ctx.font='24px sans-serif';
            ctx.fillText('City Bicycle Trips (trips)',40,40);
          }
          return canvas.toDataURL('image/png').split(',')[1];
        },withTitle);
        const asset=await post(a.context,'/api/v2/writing/visual-assets',{multipart:{
          file:{name:'synthetic-' + label + '.png',mimeType:'image/png',buffer:Buffer.from(encoded,'base64')},
          stimulus_kind:'bar_chart',
        }},201);
        const checked=await readNegative(await enqueue('ocr-' + label,{...body,visual_asset_id:asset.json.visual_asset_id}));
        results.ocrCases.push({...checked,visual_asset_id:asset.json.visual_asset_id,uploadSha256:asset.json.sha256});
        if(label==='blank'){
          await a.page.goto('/writing/result?assessment_id=' + checked.assessmentId);
          await expect(a.page.getByTestId('writing-overall-band-pill')).toContainText('Chưa chấm');
          await expect(a.page.getByTestId('writing-limitations-banner')).toContainText('Chưa xác minh được đủ dữ kiện');
          await fs.mkdir('screens',{recursive:true});
          await a.page.screenshot({path:'screens/writing-blank-uncharted.png'});
        }
      }
      results.ocrCases.push(await readNegative(await enqueue('ocr-missing',{
        ...body,stimulus_source:'none',visual_prompt_transcription_confirmed:false,
      })));
      results.ocrCases.push(await readNegative(await enqueue('ocr-mismatched-prompt',{
        ...body,visual_asset_id:visual,prompt_title:'Household Energy Consumption',
        prompt:'The bar chart compares annual Household Energy Consumption in kilowatt-hours across three regions. Summarise the main features.',
      })));
      const b=await createContext(accounts[1]);
      const denied=await post(b.context,'/api/v2/writing/submissions',{data:{...body,visual_asset_id:visual}},404);
      results.foreignVisual={status:404,code:denied.json.error?.code,requestId:denied.requestId};
    }
    if(mode==='enqueuebrokenocr'){
      results.ticket=await enqueue('ocr-tool-unavailable',{...body,visual_asset_id:visual});
      const job=await profileGet(a.context,'/api/v2/jobs/' + results.ticket.jobId);
      assert.equal(job.body.state,'queued');
    }
    if(mode==='checkbrokenocr'){
      const prior=JSON.parse(await fs.readFile('runtime-enqueuebrokenocr.json'));
      results.ocrCases=[await readNegative(prior.ticket)];
    }
  }

  if (mode === 'before' || mode === 'after') {
    const a = await createContext(accounts[0]);
    const b = await createContext(accounts[1]);
    const anon = await createContext(null);
    const checks = [
      '/api/v2/submissions/' + own.submissionId,
      '/api/v2/assessments/' + own.assessmentId,
      '/api/v2/speaking/audio-artifacts/' + audio,
      '/api/v2/writing/visual-assets/' + visual,
    ];
    results.owner = [];
    for (const route of checks) {
      const yes = await profileGet(a.context, route);
      if (route.includes('audio-artifacts')) {
        const binary = await a.context.request.get(route, {headers: {...baseHeaders, accept: 'audio/wav'}});
        results.playbackAPI = {status:binary.status(), contentType:binary.headers()['content-type'],
          contract: 'metadata only'};
        assert.match(results.playbackAPI.contentType, /application\/json/);
      }
      const no = await profileGet(b.context, route);
      const missing = await profileGet(anon.context, route);
      results.owner.push({path: route, owner: yes.status, other: no.status, anonymous: missing.status,
        ownerRequestId: yes.requestId, otherRequestId: no.requestId, anonymousRequestId: missing.requestId,
        metadata: route.includes('artifacts') || route.includes('visual-assets') ? {
          byte_length: yes.body.byte_length ?? yes.body.size_bytes, sha256: yes.body.sha256, media_type: yes.body.media_type,
        } : undefined});
      assert.equal(yes.status, 200);
      assert.equal(no.status, 404);
      assert.equal(missing.status, 401);
    }
    const historic = await profileGet(a.context, '/api/v2/assessments/' + visualAssessment);
    results.privateVisual = {assessmentId:visualAssessment, requestId: historic.requestId, quality:historic.body.quality,
      overall:historic.body.overall_estimate, limitations:historic.body.limitations, grounding:historic.body.visual_grounding};
    const me = await profileGet(a.context, '/api/v2/auth/me');
    const {csrf_token: csrf} = me.body;
    const enq = await a.context.request.post('/api/v2/assessments', {headers: {...baseHeaders, 'idempotency-key': crypto.randomUUID()}, data: {submission_id: own.submissionId}});
    const profilePath = '/api/v2/submissions/' + own.submissionId;
    const capLegacy = await profileGet(a.context, profilePath, {});
    const capExtended = await profileGet(a.context, profilePath);
    const capBad = await profileGet(a.context, profilePath, {'x-sw-api-profile':'int25r-unknown'});
    const cookies = (await a.context.cookies()).filter(c => c.name === 'sw_session').map(({name,httpOnly,sameSite,secure}) => ({name,httpOnly,sameSite,secure}));
    results.security = { csrfPresent: Boolean(csrf), csrfMissing: enq.status(), csrfCode:(await enq.json()).error?.code,
      profileLegacy:capLegacy.status, profileExtended:capExtended.status, profileUnsupported: capBad.status, profileUnsupportedCode: capBad.body.error?.code, cookies };
    assert.equal(enq.status(),403);
    assert.equal(capLegacy.status,200);
    assert.equal(capExtended.status,200);
    assert.equal(capBad.body.error?.code,'unsupported_api_profile');
    assert.equal(cookies[0]?.httpOnly, true);
    const full = evidence.find(row => row.name === 'real-speaking-single-and-full');
    const speakingId = full.requests.find(row => row.submission_id === full.result.fullSubmissionId && row.assessment_id)?.assessment_id;
    assert(speakingId, 'Expected Full Speaking assessment tied to its submission');
    await a.page.goto('/speaking/history');
    const ownedHistoryLink = a.page.locator('a[href="/speaking/result?assessment_id=' + speakingId + '"]');
    await expect(ownedHistoryLink).toBeVisible();
    await ownedHistoryLink.click();
    await expect(a.page.getByTestId('speaking-result-summary-card')).toBeVisible();
    assert.equal(await a.page.locator('audio, video').count(), 0);
    await b.page.goto('/speaking/history');
    await expect(b.page.getByRole('heading', {name: /Nhật Ký|History/i}).first()).toBeVisible();
    assert.equal(await b.page.locator('a[href="/speaking/result?assessment_id=' + speakingId + '"]').count(), 0);
    const otherSpeaking = await profileGet(b.context, '/api/v2/assessments/' + speakingId);
    assert.equal(otherSpeaking.status, 404);
    results.speakingHistory = {assessmentId: speakingId, ownerReachedResult: true, playable: false,
      otherHistoryLink: false, otherResultStatus: otherSpeaking.status};
    const oldPath = '/writing/result?assessment_id=' + own.assessmentId;
    await a.page.goto(oldPath);
    await expect(a.page.getByTestId('writing-result-summary-card')).toBeVisible();
    results.history = {requestPath: oldPath, browserPath: new URL(a.page.url()).pathname};
  }
  if (mode === 'supplemental') {
    const {context,page} = await createContext(accounts[0], {width:390,height:844});
    const list = JSON.parse(await fs.readFile('sql-after.json'));
    const speaking = list.cases.find(c => c.case==='real-speaking-single-and-full').rows.find(r => r.parts?.length===3);
    await page.goto('/speaking/result?assessment_id='+speaking.assessment_id);
    await expect(page.getByTestId('speaking-result-summary-card')).toBeVisible();
    const playback = await page.locator('audio, video, [role=button][aria-label*="Phát"], button[aria-label*="Phát"], a[download]').count();
    results.speakingResult = { assessmentId:speaking.assessment_id, embeddedPlaybackControls:playback };
    await page.screenshot({path:'screens/mobile-light-speaking-old-result.png'});
    results.progress=[];
    for (const skill of ['speaking','writing']) {
      const server = page.waitForResponse(r => r.url().includes('/api/v2/assessments?') && r.status()===200);
      await page.goto('/'+skill+'/progress');
      const r=await server;
      const body=await r.json();
      await expect(page.getByTestId(skill+'-progress-empty')).toBeVisible();
      const counts={skill, received:body.items.length, status:r.status(), expectedEmpty:true, requestId:r.headers()['x-request-id']};
      assert(counts.received>0);
      results.progress.push(counts);
    }
    const alternate = await createContext(accounts[1],{width:1024,height:768});
    await alternate.page.goto('/speaking/mock');
    const ap=alternate.page;
    let posts=0;
    alternate.context.on('request', r => {
      if(r.method()==='POST' && /\/api\/v2\/(?:speaking\/(?:submissions|audio-artifacts)|assessments)$/.test(new URL(r.url()).pathname)) posts++;
    });
    for (const p of [1,2,3]) {
      const slot=ap.getByTestId('full-speaking-slot-part'+p);
      await slot.click();
      await ap.locator('input[type=file]').setInputFiles(wavFile(p));
      await expect(slot).toContainText(/Đã lưu|Đã tải lên|Saved|Uploaded/);
    }
    const deleted=await ap.evaluate(async () => new Promise((resolve,reject) => {
      const open=indexedDB.open('lumiband_v3_media_store',1);
      open.onerror=()=>reject(open.error);
      open.onsuccess=()=>{
        const db=open.result;
        const tx=db.transaction('audio_blobs','readwrite');
        const store=tx.objectStore('audio_blobs');
        const keys=store.getAllKeys();
        let count=0;
        keys.onsuccess=()=>{
          count=keys.result.length;
          store.clear();
        };
        tx.oncomplete=()=>{db.close();resolve(count);};
        tx.onerror=()=>reject(tx.error);
      };
    }));
    assert.equal(deleted,3);
    await ap.reload();
    const banner=ap.getByText(/Không tìm thấy bản thu trên thiết bị/).first();
    await expect(banner).toBeVisible();
    const button=ap.getByTestId('full-speaking-submit-button');
    await ap.getByTestId('full-speaking-consent-audio').check();
    await ap.getByTestId('full-speaking-consent-text').check();
    const disabled=await button.isDisabled();
    if (!disabled){
      await button.click();
      await expect(ap.getByTestId('full-speaking-rejected-banner')).toBeVisible();
    }
    assert.equal(posts,0);
    results.missingIndexedDb={blobsDeleted:deleted, posts, submitDisabled:disabled, warning:(await banner.textContent())?.trim()};
    await ap.screenshot({path:'screens/missing-indexeddb-audio.png'});
    await page.goto('/writing/result?assessment_id='+visualAssessment);
    await expect(page.getByTestId('writing-result-summary-card')).toBeVisible();
    await page.screenshot({path:'screens/mobile-light-private-visual-incomplete.png'});
  }
  if (mode === 'ux') {
    await fs.mkdir('screens', {recursive:true});
    results.pages = [];
    for (const [size, viewport] of [['desktop',{width:1440,height:900}],['mobile',{width:390,height:844}]]) {
      const {context: publicContext, page: publicPage} = await createContext(null,viewport);
      const {context, page} = await createContext(accounts[0],viewport);
      for (const [theme, expected] of [['light','light'],['dark','dark']]) {
        for (const [name, url, target] of [
          ['login','/login',publicPage], ['home','/home',page], ['speaking','/speaking',page],
          ['writing','/writing',page], ['result','/writing/result?assessment_id=' + own.assessmentId,page]
        ]) {
          await target.goto(url);
          if (name === 'home') await expect(target.getByTestId('overview-signed-in-panel')).toBeVisible();
          if (name === 'login') await expect(target.getByTestId('login-submit-button')).toBeVisible();
          if (name === 'result') await expect(target.getByTestId('writing-result-summary-card')).toBeVisible();
          if (await target.locator('html').getAttribute('data-theme') !== expected) {
            const toggle = target.getByRole('button', {name: theme === 'dark' ? /Chuyển sang giao diện tối/ : /Chuyển sang giao diện.*sáng/}).first();
            if (await toggle.isVisible()) {
              await toggle.click();
            } else {
              // Keep the actual mobile viewport for capture. Open any UI theme control at desktop width first.
              await target.setViewportSize({width:1440,height:900});
              if (await toggle.isVisible()) await toggle.click();
              await target.setViewportSize(viewport);
            }
          }
          await target.screenshot({path:'screens/' + size + '-' + theme + '-' + name + '.png'});
          const layout = await target.evaluate(() => ({
            client: document.documentElement.clientWidth, scroll: document.documentElement.scrollWidth,
            theme: document.documentElement.getAttribute('data-theme'),
            brand: [...document.images].filter(img => (img.getAttribute('src') || '').includes('mimi')).map(img => img.complete && img.naturalWidth > 0),
          }));
          const axe = await new AxeBuilder({page: target}).withTags(['wcag2a','wcag2aa','wcag21a','wcag21aa','wcag22aa']).analyze();
          await target.keyboard.press('Tab');
          const focus = await target.evaluate(() => {
            const e = document.activeElement;
            const r = e?.getBoundingClientRect();
            return {tag: e?.tagName, visible: Boolean(r && r.bottom > 0 && r.top < innerHeight)};
          });
          results.pages.push({size,theme,name,layout,focus,violations:axe.violations.map(v => ({
            id:v.id,impact:v.impact,nodes:v.nodes.map(n => ({target:n.target,summary:n.failureSummary}))}))});
          await fs.writeFile('runtime-ux.json',JSON.stringify(results,null,2));
        }
      }
      await context.close();
      await publicContext.close();
    }
  }
} catch (e) {
  results.failure=String(e.message).split('\n').slice(0,4).join(' ').slice(0,500);
  process.exitCode=1;
} finally {
  await browser.close();
  await fs.writeFile('runtime-' + mode + '.json',JSON.stringify(results,null,2));
}
