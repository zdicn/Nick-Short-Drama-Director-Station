import { useEffect, useRef, useState } from 'react';
import { AlertCircle, ArrowRight, BookOpen, CheckCircle2, Clapperboard, Film, ImagePlus, KeyRound, Loader2, Plus, RefreshCw, Save, Settings2, Sparkles, Upload, Wand2 } from 'lucide-react';
import ToonflowApiSettings, { EMPTY_TOONFLOW_CONFIG, TOONFLOW_IMAGE_MODEL, type ToonflowApiConfig } from './ToonflowApiSettings';
import { dispatchDirectorDraft } from './directorDraftBus';
import { dispatchShortDramaDraft } from './shortDramaDraftBus';
import { buildShortDramaDraft, buildTrackDraft, selectDirectorReferences, type ToonflowAsset, type ToonflowFlow, type ToonflowTrack, type ToonflowWorkbench } from './toonflowWorkflow';
import { friendlyError, getApiBase } from './uiUtils';

import HelpButton from './HelpButton';

type Project = { id: number; name?: string; intro?: string; type?: string; projectType?: string; videoRatio?: string; artStyle?: string; directorManual?: string; imageModel?: string; videoModel?: string; imageQuality?: string; mode?: string | string[] };
type Script = { id: number; name?: string; content?: string };
type Model = { id: number; value: string; label?: string; type: string };
type MaterialEdit = { name: string; describe: string; prompt: string };
type Job = { id: string; projectId: number; state: string; message: string; error?: string; result?: unknown };
type Novel = { id: number; chapter?: string; chapterData?: string };
type Manual = { name?: string; directorManual?: string; data?: Array<{ label: string; data: string }> };
type Step = 'script' | 'assets' | 'video';
type Props = { onOpenDirector: () => void; onOpenShortDrama: () => void; isActive: boolean };
const inputClass = 'w-full rounded-xl border border-[#e4d8c4] bg-[#fffdf9] px-3 py-2.5 text-sm leading-6 text-[#4b3d2f] outline-none focus:border-amber-400 focus:ring-2 focus:ring-amber-100 disabled:opacity-60';
const buttonClass = 'inline-flex items-center justify-center gap-2 rounded-xl border border-[#e4d8c4] bg-white px-4 py-2.5 text-sm font-bold text-[#655344] transition hover:bg-[#fff6e8] disabled:cursor-not-allowed disabled:opacity-40';
const primaryClass = 'inline-flex items-center justify-center gap-2 rounded-xl bg-[#4b3d2f] px-5 py-3 text-sm font-black text-white shadow-sm transition hover:bg-[#65503e] disabled:cursor-not-allowed disabled:opacity-40';
const sleep = (ms: number) => new Promise((resolve) => window.setTimeout(resolve, ms));
const mediaPreview = (url: string) => (
  `${getApiBase()}/toonflow/media?url=${encodeURIComponent(url)}&v=${encodeURIComponent(url)}`
);
const typeLabel = (type: string | undefined) => ({ role: '角色', scene: '场景', tool: '道具' }[type || ''] || '素材');
const JOB_STORAGE = 'pix-toonflow-active-job-v2';
const CUSTOM_STYLE = '__custom__';
const ART_STYLE_OPTIONS = [
  ['2D_90s_japanese_anime', '90年代日式动画'],
  ['2D_chinese_guofeng', '国风二次元新国潮'],
  ['2D_flat_design', '2D 扁平设计'],
  ['2D_mature_urban_romance', '成熟都市言情二次元'],
  ['3D_anime_render', '3D 动画渲染'],
  ['3D_chinese_traditional', '国风 3D'],
  ['3D_clay_stopmotion', '黏土定格动画'],
  ['3D_guofeng_cyber', '国风赛博 3D'],
  ['realpeople_ancient_chinese', '真人古风写实'],
  ['realpeople_modern_city', '真人都市影像'],
  ['realpeople_urban_modern', '真人都市写实'],
] as const;
const ART_STYLE_ALIAS: Record<string, string> = {
  chinese_sweet_romance: '2D_mature_urban_romance',
  sweet_romance: '2D_mature_urban_romance',
};
const blankSettings = { name: '', intro: '', artStyle: '2D_chinese_guofeng', directorManual: '', videoRatio: '9:16', imageModel: TOONFLOW_IMAGE_MODEL, videoModel: '' };

async function api<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(`${getApiBase()}${path}`, body === undefined ? undefined : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.detail || payload.message || `请求失败（${response.status}）`);
  return (payload && typeof payload === 'object' && 'data' in payload ? payload.data : payload) as T;
}
const action = <T,>(name: string, payload: Record<string, unknown>) => api<T>('/toonflow/action', { action: name, payload });

const ToonflowPage = ({ onOpenDirector, onOpenShortDrama, isActive }: Props) => {
  const [connected, setConnected] = useState<boolean | null>(null);
  const [connectionText, setConnectionText] = useState('正在连接平台…');
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState<number | ''>('');
  const [scripts, setScripts] = useState<Script[]>([]);
  const [scriptId, setScriptId] = useState<number | ''>('');
  const [scriptName, setScriptName] = useState('');
  const [scriptText, setScriptText] = useState('');
  const [savedDraft, setSavedDraft] = useState({ name: '', content: '' });
  const [topic, setTopic] = useState('');
  const [step, setStep] = useState<Step>('script');
  const [flow, setFlow] = useState<ToonflowFlow>({});
  const [workbench, setWorkbench] = useState<ToonflowWorkbench>({});
  const [edits, setEdits] = useState<Record<number, MaterialEdit>>({});
  const [savedEdits, setSavedEdits] = useState<Record<number, string>>({});
  const [models, setModels] = useState<Model[]>([]);
  const imageModel = TOONFLOW_IMAGE_MODEL;
  const [apiConfig, setApiConfig] = useState<ToonflowApiConfig>(EMPTY_TOONFLOW_CONFIG);
  const [showApiSettings, setShowApiSettings] = useState(false); // 接口配置卡片默认折叠
  const [configSaving, setConfigSaving] = useState(false);
  const [resolution, setResolution] = useState('1K');
  const [planningText, setPlanningText] = useState('');
  const [busy, setBusy] = useState('');
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [progress, setProgress] = useState({ current: 0, total: 0 });
  const [assetFilter, setAssetFilter] = useState('all');
  const [showSettings, setShowSettings] = useState(false);
  const [creating, setCreating] = useState(false);
  const [settings, setSettings] = useState(blankSettings);
  const [novels, setNovels] = useState<Novel[]>([]);
  const [novelDraft, setNovelDraft] = useState({ chapter: '', chapterData: '' });
  const [manuals, setManuals] = useState<Manual[]>([]);
  const [synced, setSynced] = useState<Record<number, string>>({});
  const [pendingJob, setPendingJob] = useState(() => localStorage.getItem(JOB_STORAGE) || '');
  const working = useRef(false);
  const context = useRef('');
  const initialized = useRef(false);
  const apiCardRef = useRef<HTMLDivElement | null>(null);
  const apiToggleRef = useRef<HTMLButtonElement | null>(null);
  const settingsCardRef = useRef<HTMLDivElement | null>(null);
  const newProjectRef = useRef<HTMLButtonElement | null>(null);
  const settingsButtonRef = useRef<HTMLButtonElement | null>(null);
  context.current = `${projectId}:${scriptId}`;
  const project = projects.find((p) => p.id === projectId);
  const materials = (flow.assets || []).flatMap((asset) => [asset, ...(asset.derive || [])]);
  const shots = flow.storyboard || [];
  const tracks = (workbench.trackList || []).filter((track) => track.id != null);
  const disabled = Boolean(busy) || configSaving || !connected;
  const dirty = scriptText !== savedDraft.content || scriptName !== savedDraft.name;

  // 点击接口配置卡片以外的区域时自动收起（顶部“接口配置”按钮除外，避免与展开/收起切换冲突）
  useEffect(() => {
    if (!showApiSettings) return;
    const handlePointerDown = (event: PointerEvent) => {
      const target = event.target as Node | null;
      if (!target) return;
      if (apiCardRef.current?.contains(target) || apiToggleRef.current?.contains(target)) return;
      setShowApiSettings(false);
    };
    document.addEventListener('pointerdown', handlePointerDown, true);
    return () => document.removeEventListener('pointerdown', handlePointerDown, true);
  }, [showApiSettings]);

  // 点击“新建项目 / 项目设置”面板以外的区域时自动收起（顶部这两个按钮除外）
  useEffect(() => {
    if (!showSettings) return;
    const handlePointerDown = (event: PointerEvent) => {
      const target = event.target as Node | null;
      if (!target) return;
      if (settingsCardRef.current?.contains(target) || newProjectRef.current?.contains(target) || settingsButtonRef.current?.contains(target)) return;
      setShowSettings(false);
    };
    document.addEventListener('pointerdown', handlePointerDown, true);
    return () => document.removeEventListener('pointerdown', handlePointerDown, true);
  }, [showSettings]);

  const displayError = (reason: unknown) => setError(friendlyError(reason instanceof Error ? reason.message : reason));
  const perform = async (label: string, fn: () => Promise<void>) => {
    if (working.current) return;
    working.current = true; setBusy(label); setError(''); setMessage(''); setProgress({ current: 0, total: 0 });
    try { await fn(); } catch (reason) { displayError(reason); }
    finally { working.current = false; setBusy(''); }
  };
  const connect = async () => {
    setConnected(null); setConnectionText('正在自动登录平台…');
    void api<ToonflowApiConfig>('/toonflow/config').then(setApiConfig).catch(displayError);
    try {
      const data = await api<{ connected: boolean }>('/toonflow/connect', {});
      setConnected(data.connected); setConnectionText(data.connected ? '平台已连接' : '平台未连接');
      if (data.connected) {
        void loadProjects().catch(displayError);
        void action<Model[]>('model-list', { type: 'video' }).then(setModels).catch(displayError);
      }
    } catch (reason) { setConnected(false); setConnectionText('平台连接失败'); displayError(reason); }
  };
  const loadProjects = async (selectName?: string) => {
    const list = await api<Project[]>('/toonflow/projects', {});
    setProjects(list || []);
    if (selectName) setProjectId(list.find((p) => p.name === selectName)?.id || '');
    else setProjectId((current) => current !== '' && list.some((p) => p.id === current) ? current : list[0]?.id || '');
  };
  const loadScripts = async (id: number, preferred?: number | string) => {
    const list = await api<Script[]>('/toonflow/scripts', { projectId: id });
    if (Number(context.current.split(':')[0]) !== id) return list;
    setScripts(list || []);
    setScriptId((current) => {
      const wanted = typeof preferred === 'string' ? list.find((s) => s.name === preferred)?.id : preferred;
      return wanted && list.some((s) => s.id === wanted) ? wanted : current !== '' && list.some((s) => s.id === current) ? current : list[0]?.id || '';
    });
    return list;
  };
  const loadFlow = async (pid: number, sid: number, replaceEdits = false) => {
    const data = await api<ToonflowFlow>('/toonflow/flow-data', { projectId: pid, episodesId: sid });
    if (context.current !== `${pid}:${sid}`) return data;
    setFlow(data);
    const all = (data.assets || []).flatMap((asset) => [asset, ...(asset.derive || [])]);
    setEdits((current) => Object.fromEntries(all.map((a) => [a.id, !replaceEdits && current[a.id] ? current[a.id] : {
      name: a.name || '', describe: a.desc || a.describe || '', prompt: a.prompt || '',
    }])));
    return data;
  };
  const loadWorkbench = async (pid: number, sid: number) => {
    const data = await action<ToonflowWorkbench>('workbench-data', { projectId: pid, scriptId: sid });
    if (context.current === `${pid}:${sid}`) setWorkbench(data);
    return data;
  };
  const waitJob = async <T,>(id: string): Promise<T> => {
    let failures = 0;
    while (true) {
      let job: Job;
      try { job = await api<Job>(`/toonflow/jobs/${id}`); failures = 0; }
      catch (reason) {
        if (++failures >= 5) throw reason;
        setMessage('连接暂时不稳定，正在恢复任务状态…'); await sleep(2000); continue;
      }
      setMessage(job.message);
      if (job.state === 'completed' || job.state === 'failed') {
        localStorage.removeItem(JOB_STORAGE); setPendingJob('');
        if (job.state === 'failed') throw new Error(job.error || '任务执行失败');
        return job.result as T;
      }
      await sleep(1500);
    }
  };
  const runJob = async <T,>(name: string, payload: Record<string, unknown>): Promise<T> => {
    // Read storage rather than a render closure: serial batch jobs clear it
    // as soon as the previous job becomes terminal.
    if (localStorage.getItem(JOB_STORAGE)) throw new Error('有任务尚未确认结束，请先恢复任务状态，避免重复生成');
    if (name !== 'generate-material') requireTextKey();
    const job = await api<Job>('/toonflow/jobs', { action: name, projectId, scriptId, ...payload });
    localStorage.setItem(JOB_STORAGE, job.id); setPendingJob(job.id);
    return waitJob<T>(job.id);
  };

  useEffect(() => {
    if (!isActive || initialized.current) return;
    initialized.current = true;
    void connect();
  }, [isActive]);
  useEffect(() => {
    setScripts([]); setScriptId(''); setFlow({}); setWorkbench({}); setEdits({}); setSynced({}); setStep('script');
    if (projectId !== '') void loadScripts(projectId).catch(displayError);
  }, [projectId]);
  useEffect(() => {
    if (projectId === '' || scriptId === '') {
      setFlow({}); setWorkbench({}); setEdits({}); setSavedEdits({}); setSynced({});
      setScriptName(''); setScriptText(''); setSavedDraft({ name: '', content: '' }); return;
    }
    const script = scripts.find((s) => s.id === scriptId);
    setScriptName(script?.name || ''); setScriptText(script?.content || '');
    setSavedDraft({ name: script?.name || '', content: script?.content || '' });
    setFlow({}); setWorkbench({}); setEdits({}); setSavedEdits({}); setSynced({});
    void loadFlow(projectId, scriptId, true).catch(displayError);
  }, [projectId, scriptId]);
  useEffect(() => {
    if (!project) return;
    const savedStyle = ART_STYLE_ALIAS[project.artStyle || ''] || project.artStyle || '2D_chinese_guofeng';
    setSettings({
      name: project.name || '', intro: project.intro || '', artStyle: savedStyle,
      directorManual: project.directorManual || '', videoRatio: project.videoRatio || '9:16',
      imageModel: TOONFLOW_IMAGE_MODEL, videoModel: project.videoModel || '',
    });
  }, [project]);

  const requireScript = () => {
    if (projectId === '' || scriptId === '' || !scriptText.trim()) throw new Error('请先导入或创作剧本，并点击“保存剧本”');
    if (dirty) throw new Error('剧本有未保存的修改，请先保存后再继续');
  };
  const requireTextKey = () => {
    if (!apiConfig.has_deepseek_key) { setShowApiSettings(true); throw new Error('请先在本页“接口配置”填写并保存 DeepSeek API Key'); }
  };
  const saveApiConfig = async (payload: { deepseek_api_key?: string; pix_api_key?: string; deepseek_model?: string }) => {
    setConfigSaving(true);
    try {
      const saved = await api<ToonflowApiConfig>('/toonflow/config', payload);
      setApiConfig(saved);
    } finally { setConfigSaving(false); }
  };
  const saveScript = async () => {
    if (projectId === '' || !scriptText.trim()) throw new Error('请先选择项目并填写剧本正文');
    const name = scriptName.trim() || `剧本-${new Date().toLocaleString('zh-CN', { hour12: false })}`;
    if (scriptId !== '') await action('update-script', { id: scriptId, name, content: scriptText, assets: [] });
    else await api('/toonflow/create-script', { projectId, name, content: scriptText, assets: [] });
    setScriptName(name); setSavedDraft({ name, content: scriptText });
    await loadScripts(Number(projectId), scriptId === '' ? name : scriptId);
    setMessage('剧本已保存，请点击“提取素材及素材提示词”'); setStep('assets');
  };
  const writeScript = async () => {
    requireTextKey();
    if (!topic.trim()) throw new Error('请先写下主题、人物关系或故事创意');
    const result = await runJob<{ script_items?: Array<{ id?: number; name?: string; content?: string }> }>('write-script', {
      topic: topic.trim(),
      content: `根据以下主题创作可直接制作的短剧剧本，包含人物、场景、动作和对白。请通过完整 scriptItem 写入剧本；不要提取素材，不要生图，不要规划视频。主题与要求：\n${topic.trim()}`,
    });
    const written = result.script_items?.[0];
    if (!written?.name) throw new Error('没有收到已保存的剧本，请检查项目剧本列表，不要重复点击生成');
    const list = await loadScripts(Number(projectId), written.id ?? written.name);
    const created = written.id != null
      ? list.find((s) => s.id === written.id)
      : list.find((s) => s.name === written.name);
    if (!created?.content?.trim() || (written.content && created.content.trim() !== written.content.trim())) {
      throw new Error('剧本已生成，但页面尚未读到正确正文，请重新选择项目检查剧本列表，不要重复调用 AI');
    }
    setScriptId(created.id); setScriptName(created.name || ''); setScriptText(created.content || '');
    setSavedDraft({ name: created.name || '', content: created.content || '' });
    setStep('script'); setMessage('AI 剧本已写入，可继续编辑。确认后再保存并提取素材。');
  };
  const extract = async () => {
    requireScript();
    requireTextKey();
    if (materials.some((asset) => edits[asset.id]?.prompt !== (asset.prompt || '')) &&
      !window.confirm('素材提示词有修改。重新提取会刷新素材提示词，是否继续？')) return;
    await runJob('extract-materials', {});
    await loadFlow(Number(projectId), Number(scriptId), true);
    await loadScripts(Number(projectId), Number(scriptId));
    setStep('assets'); setMessage('素材和素材提示词已准备好，请编辑确认后再生成素材图片。');
  };
  const edit = (id: number, patch: Partial<MaterialEdit>) => {
    setEdits((current) => ({ ...current, [id]: { ...current[id], ...patch } }));
    setSavedEdits((current) => { const next = { ...current }; delete next[id]; return next; });
  };
  const saveMaterial = async (asset: ToonflowAsset) => {
    const draft = edits[asset.id];
    if (!draft?.name.trim()) throw new Error('请填写素材名称');
    await action('update-assets', { id: asset.id, ...draft });
    setSavedEdits((current) => ({ ...current, [asset.id]: draft.prompt }));
    setMessage(`“${draft.name}”的素材提示词已保存`);
  };
  const generateMaterial = async (asset: ToonflowAsset) => {
    if (!apiConfig.has_pix_api_key) { setShowApiSettings(true); throw new Error('请先在本页“接口配置”填写并保存 PIX API Key'); }
    const draft = edits[asset.id];
    const result = await runJob<{ path?: string }>('generate-material', { id: asset.id, type: asset.type, ...draft, model: imageModel, resolution });
    setSavedEdits((current) => ({ ...current, [asset.id]: draft.prompt }));
    const refreshed = await loadFlow(Number(projectId), Number(scriptId));
    // Toonflow may finish the image row before its flow query becomes
    // consistent. Use the completed job URL immediately, then keep the
    // refreshed server data when it is available.
    if (result?.path && !(refreshed.assets || []).some((item) => item.id === asset.id && item.src)) {
      setFlow((current) => ({
        ...current,
        assets: (current.assets || []).map((item) => item.id === asset.id
          ? { ...item, src: result.path, state: '已完成', errorReason: '' }
          : item),
      }));
    }
  };
  const generateMaterials = async (all = false) => {
    requireScript();
    const missing = materials.find((a) => !edits[a.id]?.prompt.trim());
    if (missing) throw new Error(`请先为“${missing.name}”补全素材提示词`);
    if (all && materials.some((asset) => asset.src) &&
      !window.confirm('“生成全部资产”会重新生成已有图片并消耗额度，确认继续吗？')) return;
    const pending = all ? materials : materials.filter((asset) => !asset.src);
    if (!pending.length) { setMessage('所有素材都有图片，如需重做请点击各素材的“重新生成”'); return; }
    setProgress({ current: 0, total: pending.length });
    for (let i = 0; i < pending.length; i++) {
      setProgress({ current: i + 1, total: pending.length }); await generateMaterial(pending[i]);
    }
    setMessage(`${all ? '已重新生成' : '已生成'} ${pending.length} 个素材，确认图片后可进入第 3 步。`);
  };
  const planShots = async () => {
    requireScript();
    requireTextKey();
    if (!materials.length) throw new Error('请先在第 2 步提取素材及素材提示词');
    if (shots.length) throw new Error('当前已有分镜，保留已有分镜可避免重复添加。请直接生成视频提示词。');
    await runJob('plan-shots', {
      content: `根据当前已保存剧本和已提取的素材名称、描述及提示词建立分镜面板，按剧情顺序填写画面、videoDesc、时长及准确的 associateAssetsIds。
素材图片允许尚未生成；缺少图片不阻止分镜规划，按现有素材文字信息规划，不要求先生成图片。
每个分镜单独使用不同的 track 分组编号（从 1 开始），不要把整集合并到一个轨道。
只规划并写入分镜，不生成图片或视频，不重新提取素材，不得引用不存在的资产，不改变原对白。
附加要求：${planningText.trim() || '按剧情自然安排镜头和时长。'}`,
    });
    const next = await loadFlow(Number(projectId), Number(scriptId));
    if (!next.storyboard?.length) throw new Error('没有读取到新分镜，请检查制作智能体日志');
    setMessage(`已规划 ${next.storyboard.length} 个分镜，尚未生成 H3 视频提示词。`);
    return next;
  };
  const downloadMaterial = async (url: string, name: string) => {
    // Toonflow preview URLs are thumbnails. Use originals for generation.
    const response = await fetch(mediaPreview(url.replace('/oss/smallImage/', '/oss/')));
    if (!response.ok) throw new Error(`素材下载失败（${response.status}），本镜头不会以缺失素材回填`);
    const blob = await response.blob();
    if (!blob.size || !/^(image|video|audio)\//.test(blob.type)) throw new Error('素材返回了空文件或非媒体内容');
    return new File([blob], name, { type: blob.type });
  };
  const syncTrack = async (track: ToonflowTrack, index: number, source = flow) => {
    const draft = await buildTrackDraft(Number(projectId), Number(scriptId), track, index, source, project?.videoRatio || '9:16', downloadMaterial);
    dispatchDirectorDraft(draft);
    setSynced((current) => ({ ...current, [Number(track.id)]: track.prompt || '' }));
  };
  const syncTrackWhenReady = async (track: ToonflowTrack, index: number, source = flow) => {
    // Prompt generation needs only metadata; imports still require real files.
    if (selectDirectorReferences(track).some((media) => !media.src)) return false;
    await syncTrack(track, index, source);
    return true;
  };
  const syncTracksToShortDrama = async (tracksToImport: ToonflowTrack[], source = flow, importMode: 'replace' | 'merge' = 'replace') => {
    const draft = await buildShortDramaDraft(Number(projectId), Number(scriptId), tracksToImport, source, downloadMaterial);
    draft.importMode = importMode;
    dispatchShortDramaDraft(draft);
    onOpenShortDrama();
  };
  const generateVideoPrompts = async (force = false) => {
    requireScript();
    if (!materials.length) throw new Error('请先在第 2 步提取素材及素材提示词');
    const source = shots.length ? await loadFlow(Number(projectId), Number(scriptId)) : await planShots();
    const data = await loadWorkbench(Number(projectId), Number(scriptId));
    const list = (data.trackList || []).filter((track) => track.id != null);
    if (!list.length) throw new Error('分镜尚未建立视频轨道，请检查分镜规划结果');
    if (force && !window.confirm('重新生成全部会再次使用 AI 接口并覆盖已有视频提示词，是否继续？')) return;
    setProgress({ current: 0, total: list.length });
    let pendingSync = 0;
    for (let i = 0; i < list.length; i++) {
      const track = list[i]; setProgress({ current: i + 1, total: list.length });
      const prompt = !force && track.prompt?.trim() ? track.prompt : await runJob<string>('video-prompt', {
        trackId: track.id, info: (track.medias || []).filter((m) => m.id != null).map((m) => ({ id: m.id, sources: m.sources || 'storyboard' })),
      });
      list[i] = { ...track, prompt }; setWorkbench({ ...data, trackList: [...list] });
      const syncedNow = await syncTrackWhenReady(list[i], i, source);
      if (!syncedNow) pendingSync += 1;
      setMessage(syncedNow
        ? `第 ${i + 1}/${list.length} 个镜头的 H3 提示词和素材已回填导演台`
        : `第 ${i + 1}/${list.length} 个镜头的 H3 提示词已保存，素材图片未齐，暂未回填`);
    }
    setMessage(pendingSync
      ? `已完成 ${list.length} 个镜头的 H3 提示词，${pendingSync} 个镜头待素材图片齐全后回填；其余镜头已回填。未提交视频任务。`
      : `已完成 ${list.length} 个镜头并逐镜头回填。未提交视频任务，请前往导演台检查后加入队列。`);
  };
  const refresh = async () => {
    if (projectId === '') return;
    await loadScripts(projectId, scriptId === '' ? undefined : scriptId);
    if (scriptId !== '') {
      await loadFlow(projectId, scriptId);
      if (step === 'video') await loadWorkbench(projectId, scriptId);
    }
    setMessage('数据已刷新，未保存的素材提示词不会被覆盖');
  };
  const saveProject = async () => {
    if (!settings.name.trim() || !settings.imageModel || !settings.videoModel) throw new Error('请填写项目名称，选择图像模型和 MiniMax H3 视频模型');
    const payload = {
      ...settings, imageModel: TOONFLOW_IMAGE_MODEL, type: creating ? '短剧' : project?.type || '短剧', projectType: creating ? '短剧' : project?.projectType || '短剧',
      imageQuality: creating ? '1K' : project?.imageQuality || '1K',
      mode: creating ? JSON.stringify(['imageReference:9']) : typeof project?.mode === 'string' ? project.mode : JSON.stringify(project?.mode || ['imageReference:9']),
    };
    if (creating) await api('/toonflow/create-project', payload);
    else await action('edit-project', { ...payload, id: projectId });
    await loadProjects(settings.name); setCreating(false); setShowSettings(false); setMessage('项目配置已保存');
  };
  const enterStep = (next: Step) => {
    setError('');
    if (next !== 'script') { try { requireScript(); } catch (reason) { displayError(reason); return; } }
    setStep(next);
    if (next === 'video' && projectId !== '' && scriptId !== '' && shots.length) void loadWorkbench(projectId, scriptId).catch(displayError);
  };
  const newScript = () => {
    if (dirty && !window.confirm('当前剧本尚未保存，确定新建剧本吗？')) return;
    setScriptId(''); setScriptName(''); setScriptText(''); setSavedDraft({ name: '', content: '' });
    setFlow({}); setWorkbench({}); setEdits({}); setStep('script');
  };

  return (
    <main className="flex h-screen min-w-0 flex-col overflow-hidden bg-[#f8f3eb] p-4">
      <header className="shrink-0 rounded-2xl border border-[#eadfce] bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div><h2 className="flex items-center gap-2 text-2xl font-black text-[#3f3125]"><Film className="text-amber-600" />Pix短剧工作台<HelpButton tab="toonflow" /></h2>
            <p className="mt-2 text-sm leading-6 text-[#8f7b66]">Pix 短剧工作台负责从主题或剧本出发，提取角色场景道具、生成素材图和 H3 镜头提示词，并逐镜头回填到导演台完成视频生成。</p></div>
          <button type="button" onClick={() => void connect()} disabled={Boolean(busy)} className={`flex items-center gap-2 rounded-full px-3 py-2 text-xs font-bold ${connected ? 'bg-emerald-50 text-emerald-700' : connected === false ? 'bg-red-50 text-red-600' : 'bg-amber-50 text-amber-700'}`}>
            {connected ? <CheckCircle2 size={15} /> : connected === false ? <AlertCircle size={15} /> : <Loader2 size={15} className="animate-spin" />}{connectionText}<RefreshCw size={13} /></button>
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-2">
          <select aria-label="短剧项目" value={projectId} disabled={disabled} onChange={(e) => { if (!dirty || window.confirm('剧本尚未保存，确认切换项目吗？')) setProjectId(e.target.value ? Number(e.target.value) : ''); }} className={`${inputClass} max-w-xs`}>
            <option value="">选择短剧项目</option>{projects.map((p) => <option key={p.id} value={p.id}>{p.name || `项目 ${p.id}`}</option>)}</select>
          <button ref={newProjectRef} className={buttonClass} disabled={disabled} onClick={() => {
            const video = models.find((m) => /minimax.*h3/i.test(m.value));
            setCreating(true); setSettings({ ...blankSettings, videoModel: video ? `${video.id}:${video.value}` : '' }); setShowSettings(true);
          }}><Plus size={15} />新建项目</button>
          <button ref={settingsButtonRef} className={buttonClass} disabled={disabled || projectId === ''} onClick={() => { setCreating(false); setShowSettings(!showSettings); }}><Settings2 size={15} />项目设置</button>
          <button ref={apiToggleRef} className={buttonClass} disabled={Boolean(busy)} onClick={() => setShowApiSettings((shown) => !shown)}><KeyRound size={15} />接口配置<span className={`h-2 w-2 rounded-full ${apiConfig.has_deepseek_key && apiConfig.has_pix_api_key ? 'bg-emerald-500' : 'bg-amber-400'}`} /></button>
        </div>
      </header>
      <nav className="my-3 grid shrink-0 grid-cols-3 gap-2" aria-label="创作步骤">
        {([['script', '导入 / AI 写剧本', BookOpen], ['assets', '提取、编辑并生成素材', ImagePlus], ['video', '生成分镜视频提示词', Clapperboard]] as const).map(([key, label, Icon], index) => (
          <button key={key} disabled={Boolean(busy) || projectId === ''} onClick={() => enterStep(key)} className={`flex items-center gap-3 rounded-2xl border p-3 text-left transition ${step === key ? 'border-[#4b3d2f] bg-[#4b3d2f] text-white shadow-md' : 'border-[#eadfce] bg-white text-[#776351]'} disabled:opacity-50`}>
            <span className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-sm font-black ${step === key ? 'bg-white/15' : 'bg-amber-50 text-amber-700'}`}>{index + 1}</span><span className="text-sm font-black">{label}</span><Icon size={17} className="ml-auto hidden shrink-0 xl:block" /></button>
        ))}
      </nav>
      {error && <div role="alert" className="mb-3 flex shrink-0 items-start gap-2 rounded-xl border border-red-200 bg-red-50 p-3 text-sm leading-6 text-red-700"><AlertCircle size={17} className="mt-1 shrink-0" />{error}<button className="ml-auto shrink-0" onClick={() => setError('')}>关闭</button></div>}
      {(busy || message) && <div aria-live="polite" className="mb-3 flex shrink-0 items-center gap-2 rounded-xl border border-amber-200 bg-amber-50 p-3 text-sm text-[#7b590c]">{busy ? <Loader2 size={16} className="shrink-0 animate-spin" /> : <CheckCircle2 size={16} className="shrink-0" />}<span>{(message || busy).replace('正在使用 Toonflow 工作台生成 H3 视频提示词', '正在使用 Pix 工作台生成 H3 视频提示词')}{busy && progress.total > 0 ? `（${progress.current}/${progress.total}）` : ''}</span></div>}
      {pendingJob && !busy && <div className="mb-3 flex shrink-0 flex-wrap items-center gap-2 rounded-xl bg-blue-50 p-3 text-sm text-blue-800"><span>有后台操作尚未确认结束，请先恢复状态，避免重复调用。</span><button className={buttonClass} onClick={() => void perform('恢复任务状态', async () => { const job = await api<Job>(`/toonflow/jobs/${pendingJob}`); await waitJob(pendingJob); if (projectId === job.projectId) await refresh(); setMessage('状态已恢复，结果已保存。可继续生成缺失视频提示词或回填已有提示词。'); })}>恢复任务状态</button><button className={buttonClass} onClick={() => { if (window.confirm('仅清除浏览器记录，不会取消后台任务。清除后请先刷新检查结果，避免重复操作。')) { localStorage.removeItem(JOB_STORAGE); setPendingJob(''); } }}>清除记录</button></div>}
      <section className="custom-scrollbar min-h-0 flex-1 overflow-y-auto rounded-2xl border border-[#eadfce] bg-white/90 p-5 shadow-sm">
        {showApiSettings && <div ref={apiCardRef}><ToonflowApiSettings config={apiConfig} disabled={Boolean(busy) || Boolean(pendingJob)} onSave={saveApiConfig} /></div>}
        {showSettings && <div ref={settingsCardRef}><div className="mb-5 rounded-2xl border border-amber-200 bg-[#fffaf0] p-5">
          <h3 className="mb-4 text-lg font-black text-[#4b3d2f]">{creating ? '创建短剧项目' : '项目配置'}</h3>
          <div className="grid gap-3 md:grid-cols-2">
            <label className="text-xs font-bold text-[#776351]">项目名称<input className={`${inputClass} mt-1`} value={settings.name} disabled={Boolean(busy)} onChange={(e) => setSettings((s) => ({ ...s, name: e.target.value }))} /></label>
            <label className="text-xs font-bold text-[#776351]">视觉风格<select className={`${inputClass} mt-1`} value={ART_STYLE_OPTIONS.some(([value]) => value === settings.artStyle) ? settings.artStyle : CUSTOM_STYLE} disabled={Boolean(busy)} onChange={(e) => {
              const value = e.target.value;
              if (value === CUSTOM_STYLE) {
                setSettings((s) => ({ ...s, artStyle: ART_STYLE_OPTIONS.some(([item]) => item === s.artStyle) ? '' : s.artStyle }));
              } else {
                setSettings((s) => ({ ...s, artStyle: value }));
              }
            }}><option value="">请选择视觉风格</option>{ART_STYLE_OPTIONS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}<option value={CUSTOM_STYLE}>自定义（填写目录名）</option></select>
              {(!ART_STYLE_OPTIONS.some(([value]) => value === settings.artStyle)) && <input className={`${inputClass} mt-2`} value={settings.artStyle} disabled={Boolean(busy)} placeholder="例如：my_custom_style" onChange={(e) => { setSettings((s) => ({ ...s, artStyle: e.target.value })); }} />}
            </label>
            <label className="text-xs font-bold text-[#776351]">视频比例<input className={`${inputClass} mt-1`} value={settings.videoRatio} disabled={Boolean(busy)} onChange={(e) => setSettings((s) => ({ ...s, videoRatio: e.target.value }))} placeholder="例如：9:16" /></label>
            <label className="text-xs font-bold text-[#776351]">导演手册目录名（可留空）<input className={`${inputClass} mt-1`} value={settings.directorManual} disabled={Boolean(busy)} onChange={(e) => setSettings((s) => ({ ...s, directorManual: e.target.value }))} /></label>
            <label className="text-xs font-bold text-[#776351] md:col-span-2">项目简介<textarea className={`${inputClass} mt-1`} rows={3} value={settings.intro} onChange={(e) => setSettings((s) => ({ ...s, intro: e.target.value }))} /></label>
          </div><div className="mt-4 flex gap-2"><button className={primaryClass} disabled={disabled} onClick={() => void perform('保存项目配置', saveProject)}><Save size={15} />保存配置</button><button className={buttonClass} onClick={() => setShowSettings(false)}>收起</button></div>
        </div></div>}
        {projectId === '' ? <div className="py-20 text-center text-[#8f7b66]"><Film size={42} className="mx-auto mb-4 text-[#d4b97b]" /><h3 className="text-lg font-black">选择或新建一个短剧项目</h3><p className="mt-2 text-sm">已有剧本直接导入，没有剧本就写主题，让 AI 帮你创作。</p></div> : <>
          <div className="mb-5 flex flex-wrap items-center gap-2 border-b border-[#f0e7d8] pb-4">
            <span className="text-sm font-bold text-[#776351]">当前剧本</span><select className={`${inputClass} max-w-sm`} aria-label="当前剧本" value={scriptId} disabled={disabled} onChange={(e) => { if (!dirty || window.confirm('剧本修改尚未保存，确认切换吗？')) { setScriptId(e.target.value ? Number(e.target.value) : ''); setStep('script'); } }}><option value="">新剧本（尚未保存）</option>{scripts.map((s) => <option key={s.id} value={s.id}>{s.name || `剧本 ${s.id}`}</option>)}</select><button className={buttonClass} disabled={disabled} onClick={newScript}><Plus size={15} />新剧本</button>{dirty && <span className="text-xs font-bold text-amber-600">有未保存修改</span>}
          </div>
          {step === 'script' && <div className="space-y-5">
            <div className="grid gap-5 xl:grid-cols-[minmax(0,1.7fr)_minmax(280px,1fr)]">
              <div className="rounded-2xl border border-[#eadfce] p-5"><div className="flex flex-wrap items-center justify-between gap-2"><h3 className="text-lg font-black text-[#4b3d2f]">有剧本？直接导入</h3><label className={`${buttonClass} cursor-pointer`}><Upload size={15} />导入 TXT / Markdown<input type="file" className="hidden" accept=".txt,.md,.markdown" disabled={disabled} onChange={(e) => {
                const file = e.target.files?.[0]; if (file) void perform('导入剧本', async () => {
                  const text = await file.text(); if (text.includes('\uFFFD')) throw new Error('文件不是 UTF-8 编码，请转为 UTF-8 后再导入');
                  if (!text.trim()) throw new Error('文件内容为空');
                  setScriptText(text.replace(/^\uFEFF/, '')); setScriptName(file.name.replace(/\.[^.]+$/, '')); setMessage('剧本已导入，检查正文后请保存');
                }); e.target.value = '';
              }} /></label></div>
                <p className="mt-2 text-xs leading-6 text-[#8f7b66]">也可以直接粘贴全文。剧情、动作、对白尽量写清楚，不需要先录入小说章节。</p>
                <label className="mt-4 block text-xs font-bold text-[#776351]">剧本名称<input className={`${inputClass} mt-1`} value={scriptName} disabled={disabled} onChange={(e) => setScriptName(e.target.value)} placeholder="例如：雨夜便利店 · 第 1 集" /></label>
                <label className="mt-4 block text-xs font-bold text-[#776351]">剧本正文<textarea className={`${inputClass} mt-1 min-h-[360px] resize-y`} rows={14} value={scriptText} disabled={disabled} onChange={(e) => setScriptText(e.target.value)} placeholder="粘贴完整剧本，或导入文本文件…" /></label>
                <button className={`${primaryClass} mt-4`} disabled={disabled || !scriptText.trim()} onClick={() => void perform('保存剧本', saveScript)}><Save size={16} />保存剧本并进入素材<ArrowRight size={15} /></button>
              </div>
              <div className="self-start rounded-2xl border border-violet-100 bg-violet-50/50 p-5"><h3 className="flex items-center gap-2 text-lg font-black text-violet-900"><Sparkles size={19} />没有剧本？从主题开始</h3><p className="mt-2 text-xs leading-6 text-violet-700">写下主题、人物关系、故事冲突、风格和大致时长。AI 只创作剧本，不会自动提取或生成素材。</p><textarea className={`${inputClass} mt-4 resize-y`} rows={8} disabled={disabled} value={topic} onChange={(e) => setTopic(e.target.value)} placeholder="例如：夜班店员发现每晚来的客人是未来的自己。两位角色，悬疑温情风格，约 60 秒，最后留一个反转。" /><button className={`${primaryClass} mt-4 w-full bg-violet-600 hover:bg-violet-700`} disabled={disabled || !topic.trim()} onClick={() => void perform('AI 写剧本', writeScript)}><Sparkles size={16} />根据主题 AI 写剧本</button><p className="mt-3 text-xs leading-6 text-violet-600">生成后在左侧检查修改，确认后再进入素材步骤。使用本页填写的 DeepSeek 推理 Key。</p></div>
            </div>
            <details className="rounded-2xl border border-[#eadfce] p-4"><summary className="cursor-pointer text-sm font-bold text-[#776351]">可选：小说章节 / 视觉与导演手册（不改变操作顺序）</summary><button className={`${buttonClass} mt-4`} disabled={disabled} onClick={() => void perform('读取项目参考资料', async () => {
              const [n, m, d] = await Promise.all([action<Novel[]>('novel-data', { projectId }), action<Manual[]>('visual-manuals', {}), action<Manual[]>('director-manuals', {})]);
              setNovels(n); setManuals([...m, ...d]); setMessage('参考资料已读取');
            })}><RefreshCw size={14} />读取资料</button>
              <div className="mt-4 grid gap-4 lg:grid-cols-2"><div><div className="text-sm font-black text-[#4b3d2f]">小说原文库</div>{novels.map((n) => <details key={n.id} className="mt-2 rounded-xl border p-3"><summary className="cursor-pointer text-sm">{n.chapter || '未命名章节'}</summary><p className="mt-3 whitespace-pre-wrap text-sm leading-7">{n.chapterData}</p></details>)}<input className={`${inputClass} mt-3`} value={novelDraft.chapter} onChange={(e) => setNovelDraft((d) => ({ ...d, chapter: e.target.value }))} placeholder="章节标题" /><textarea className={`${inputClass} mt-2`} rows={4} value={novelDraft.chapterData} onChange={(e) => setNovelDraft((d) => ({ ...d, chapterData: e.target.value }))} placeholder="可选的小说原文" /><button className={`${buttonClass} mt-2`} disabled={disabled || !novelDraft.chapterData.trim()} onClick={() => void perform('保存章节', async () => {
                await action('add-novel', { projectId, data: [{ ...novelDraft, index: novels.length + 1, reel: '' }] });
                setNovels(await action<Novel[]>('novel-data', { projectId })); setNovelDraft({ chapter: '', chapterData: '' }); setMessage('章节已保存');
              })}>保存章节</button></div>
                <div><div className="text-sm font-black text-[#4b3d2f]">视觉与导演手册</div>{manuals.map((m, i) => <details key={i} className="mt-2 rounded-xl border p-3"><summary className="cursor-pointer text-sm">{m.name || m.directorManual || `手册 ${i + 1}`}</summary>{(m.data || []).map((entry, j) => <div key={j} className="mt-3"><b className="text-xs">{entry.label}</b><p className="mt-1 whitespace-pre-wrap text-xs leading-6">{entry.data}</p></div>)}</details>)}</div></div>
            </details>
          </div>}
          {step === 'assets' && <div className="space-y-5">
            <div className="rounded-2xl border border-amber-100 bg-amber-50/50 p-5"><h3 className="text-lg font-black text-[#4b3d2f]">从剧本提取素材，先看提示词，再生成图片</h3><p className="mt-2 text-sm leading-7 text-[#8f7b66]">提取会识别角色、场景和道具，并补齐各素材的生图提示词。提示词可以编辑；只有点击生成素材才会调用图像模型。</p><button className={`${primaryClass} mt-4`} disabled={disabled || scriptId === '' || dirty} onClick={() => void perform('提取素材及素材提示词', extract)}><Wand2 size={16} />{materials.length ? '重新提取素材及素材提示词' : '提取素材及素材提示词'}</button></div>
            {materials.length > 0 && <>
              <div className="flex flex-wrap items-end gap-3"><label className="text-xs font-bold text-[#776351]">图片质量<select className={`${inputClass} mt-1`} value={resolution} disabled={disabled} onChange={(e) => setResolution(e.target.value)}>{['1K', '2K', '4K'].map((r) => <option key={r}>{r}</option>)}</select></label><button className={primaryClass} disabled={disabled} onClick={() => void perform('生成全部资产', () => generateMaterials(true))}><ImagePlus size={16} />生成全部资产</button><button className={buttonClass} disabled={disabled} onClick={() => void perform('生成未生成资产', () => generateMaterials(false))}><ImagePlus size={16} />生成未生成资产</button><button className={buttonClass} disabled={disabled} onClick={() => enterStep('video')}>素材确认，进入分镜<ArrowRight size={15} /></button></div>
              <p className="text-xs leading-6 text-[#8f7b66]">批量生成按当前编辑后的提示词执行，不覆盖已有图片。角色图沿用四视图规范，场景和道具使用其原生规则。</p>
              <div className="flex flex-wrap gap-2">{[['all', '全部'], ['role', '角色'], ['scene', '场景'], ['tool', '道具']].map(([value, label]) => <button key={value} onClick={() => setAssetFilter(value)} className={`rounded-full px-4 py-2 text-xs font-bold ${assetFilter === value ? 'bg-[#4b3d2f] text-white' : 'bg-[#f5eee3] text-[#776351]'}`}>{label}</button>)}</div>
              <div className="grid gap-4 xl:grid-cols-2">{materials.filter((a) => assetFilter === 'all' || a.type === assetFilter).map((asset) => {
                const draft = edits[asset.id] || { name: asset.name || '', describe: asset.desc || '', prompt: asset.prompt || '' };
                return <article key={asset.id} className="rounded-2xl border border-[#eadfce] bg-white p-4"><div className="flex items-center justify-between gap-2"><span className="rounded-full bg-amber-50 px-3 py-1 text-xs font-black text-amber-800">{typeLabel(asset.type)}</span><span className={`text-xs font-bold ${asset.src ? 'text-emerald-600' : 'text-[#a3917f]'}`}>{asset.src ? '素材已生成' : '等待生成图片'}</span></div><div className="mt-3 grid gap-4 sm:grid-cols-[150px_minmax(0,1fr)]"><div className="flex aspect-square items-center justify-center overflow-hidden rounded-xl border border-[#eee4d4] bg-[#fbf7f0]">{asset.src ? <img className="h-full w-full object-contain" alt={draft.name} src={mediaPreview(asset.src)} /> : <ImagePlus className="text-[#d3c3aa]" size={32} />}</div><div><label className="text-xs font-bold text-[#776351]">素材名称<input className={`${inputClass} mt-1`} value={draft.name} disabled={disabled} onChange={(e) => edit(asset.id, { name: e.target.value })} /></label><label className="mt-2 block text-xs font-bold text-[#776351]">素材描述<textarea className={`${inputClass} mt-1`} rows={2} value={draft.describe} disabled={disabled} onChange={(e) => edit(asset.id, { describe: e.target.value })} /></label></div></div><label className="mt-3 block text-xs font-bold text-[#776351]">生图提示词（可编辑）<textarea className={`${inputClass} mt-1 min-h-[160px] resize-y`} rows={6} value={draft.prompt} disabled={disabled} onChange={(e) => edit(asset.id, { prompt: e.target.value })} /></label>{asset.errorReason && <p className="mt-2 text-xs text-red-600">{asset.errorReason}</p>}<div className="mt-3 flex flex-wrap gap-2"><button className={buttonClass} disabled={disabled} onClick={() => void perform('保存素材提示词', () => saveMaterial(asset))}><Save size={14} />{savedEdits[asset.id] === draft.prompt ? '已保存' : '保存提示词'}</button><button className={buttonClass} disabled={disabled} onClick={() => void perform('重新生成素材提示词', async () => {
                  if (draft.prompt.trim() && !window.confirm('重新生成将覆盖该素材提示词，是否继续？')) return;
                  requireTextKey();
                  const result = await runJob<{ prompt: string }>('polish-material', { id: asset.id, type: asset.type, ...draft });
                  edit(asset.id, { prompt: result.prompt }); setSavedEdits((s) => ({ ...s, [asset.id]: result.prompt })); setMessage('素材提示词已重新生成，尚未生图');
                })}><Sparkles size={14} />重写提示词</button><button className={primaryClass} disabled={disabled || !imageModel || !draft.prompt.trim()} onClick={() => void perform('生成素材图片', async () => {
                  if (asset.src && !window.confirm('确认重新生成该素材图片？')) return;
                  await generateMaterial(asset); setMessage(`“${draft.name}”图片已生成`);
                })}><ImagePlus size={14} />{asset.src ? '重新生成' : '生成素材'}</button></div></article>;
              })}</div>
            </>}
          </div>}
          {step === 'video' && <div className="space-y-5">
            <div className="rounded-2xl border border-blue-100 bg-blue-50/40 p-5"><h3 className="text-lg font-black text-[#4b3d2f]">生成每个分镜的视频提示词</h3><p className="mt-2 text-sm leading-7 text-[#8f7b66]">使用视频工作台原有的 MiniMax H3 模板，不把分镜画面描述当作视频提示词。无需等待素材图片生成即可规划分镜和生成提示词；图片齐全的镜头立即回填导演台，缺图的镜头先保存提示词，补图后再回填。</p><label className="mt-3 block text-xs font-bold text-[#776351]">分镜规划要求（可选）<textarea className={`${inputClass} mt-1`} disabled={disabled} rows={3} value={planningText} onChange={(e) => setPlanningText(e.target.value)} placeholder="例如：8 个镜头，每个镜头 5～8 秒，开头近景，结尾留悬念。" /></label><div className="mt-4 flex flex-wrap gap-2"><button className={primaryClass} disabled={disabled || dirty || scriptId === ''} onClick={() => void perform('生成分镜视频提示词', () => generateVideoPrompts())}><Wand2 size={16} />{tracks.some((t) => t.prompt?.trim()) ? '继续生成缺失提示词并逐镜头回填' : '生成每一分镜的视频提示词'}</button>{!shots.length && <button className={buttonClass} disabled={disabled || dirty} onClick={() => void perform('规划分镜', async () => {
              await planShots(); await loadWorkbench(Number(projectId), Number(scriptId));
            })}><Clapperboard size={15} />仅规划分镜，先检查内容</button>}{tracks.some((t) => t.prompt?.trim()) && <button className={buttonClass} disabled={disabled} onClick={() => void perform('重新生成视频提示词', () => generateVideoPrompts(true))}><RefreshCw size={15} />重新生成全部提示词</button>}{tracks.some((t) => t.prompt?.trim()) && <button className={`${buttonClass} border-lime-200 text-lime-700`} disabled={disabled} onClick={() => void perform('回填全部镜头到长视频生成流水台', async () => {
              await syncTracksToShortDrama(tracks.filter((track) => track.prompt?.trim()), flow); setMessage('全部镜头、素材和提示词已回填到长视频生成流水台');
            })}><Clapperboard size={15} />回填到长视频生成流水台</button>}<button className={`${buttonClass} border-emerald-200 text-emerald-700`} onClick={onOpenDirector}>打开 PixAi 导演台<ArrowRight size={15} /></button></div><p className="mt-3 text-xs leading-6 text-blue-700">没有分镜时，主按钮先按剧本规划，再逐个生成 H3 提示词；已有提示词默认复用。视频提示词可以回填导演台，也可以回填到长视频生成流水台继续分段生成。</p></div>
            {shots.length > 0 && <details className="rounded-2xl border border-[#eadfce] p-4" open={!tracks.length}><summary className="cursor-pointer text-sm font-black text-[#776351]">分镜规划 · {shots.length} 个分镜（不是最终视频提示词）</summary><div className="mt-4 grid gap-3 md:grid-cols-2">{shots.map((shot, index) => <div key={shot.id || index} className="rounded-xl bg-[#fffaf2] p-4"><div className="text-sm font-black text-[#4b3d2f]">分镜 {index + 1} · {shot.duration || 5} 秒</div><p className="mt-2 whitespace-pre-wrap text-sm leading-7 text-[#776351]">{shot.videoDesc || shot.prompt}</p><div className="mt-2 flex flex-wrap gap-1">{(shot.associateAssetsIds || []).map((id) => <span key={id} className="rounded-full bg-white px-2 py-1 text-xs text-[#8f7b66]">{materials.find((a) => a.id === id)?.name || '未知素材'}</span>)}</div></div>)}</div><button className={`${buttonClass} mt-4`} disabled={disabled} onClick={() => void perform('生成分镜预览图', async () => {
              await action('generate-storyboard-images', { projectId, scriptId, storyboardIds: shots.map((s) => s.id).filter(Boolean) });
              setMessage('已提交分镜预览图生成，请稍后刷新。此操作不会生成视频。');
            })}><ImagePlus size={15} />可选：生成分镜预览图</button></details>}
            <div className="space-y-4">{tracks.map((track, index) => <article key={track.id} className="rounded-2xl border border-[#eadfce] p-5"><div className="flex flex-wrap items-center justify-between gap-2"><h4 className="text-base font-black text-[#4b3d2f]">镜头 {index + 1} · {track.duration || 5} 秒</h4><span className={`text-xs font-bold ${synced[Number(track.id)] === track.prompt && track.prompt ? 'text-emerald-600' : 'text-[#a3917f]'}`}>{synced[Number(track.id)] === track.prompt && track.prompt ? '已回填导演台' : track.prompt ? 'H3 提示词已生成' : '等待生成 H3 提示词'}</span></div><div className="mt-3 flex flex-wrap gap-2">{(track.medias || []).filter((m) => m.sources === 'assets').map((m) => <span key={`${m.sources}:${m.id}`} className="rounded-full bg-[#f7f1e6] px-3 py-1 text-xs font-bold text-[#88725a]">{m.name || '素材'}{!m.src ? '（未生成）' : ''}</span>)}</div><pre className="mt-3 max-h-[480px] overflow-y-auto whitespace-pre-wrap break-words rounded-xl bg-[#fbf8f2] p-4 font-sans text-sm leading-7 text-[#6d5947]">{track.prompt || '这里将显示视频工作台生成的完整 H3 提示词。'}</pre><div className="mt-3 flex flex-wrap gap-2"><button className={buttonClass} disabled={disabled} onClick={() => void perform(`生成镜头 ${index + 1} 提示词`, async () => {
              if (track.prompt && !window.confirm('该镜头已有提示词，确认重新调用 AI 生成吗？')) return;
              requireTextKey();
              const prompt = await runJob<string>('video-prompt', { trackId: track.id, info: (track.medias || []).filter((m) => m.id != null).map((m) => ({ id: m.id, sources: m.sources || 'storyboard' })) });
              const updated = { ...track, prompt }; setWorkbench((w) => ({ ...w, trackList: (w.trackList || []).map((t) => t.id === track.id ? updated : t) }));
              const syncedNow = await syncTrackWhenReady(updated, index);
              setMessage(syncedNow ? `镜头 ${index + 1} 已生成并回填` : `镜头 ${index + 1} 的 H3 提示词已保存，素材图片未齐；补齐图片后可点击“仅回填当前镜头”，无需重新调用 AI`);
            })}><Sparkles size={14} />{track.prompt ? '重新生成本镜头提示词' : '生成本镜头提示词'}</button><button className={buttonClass} disabled={disabled || !track.prompt?.trim()} onClick={() => void perform('回填当前镜头', async () => {
              await syncTrack(track, index); setMessage(`镜头 ${index + 1} 已回填，没有重新调用 AI`);
            })}><ArrowRight size={14} />仅回填当前镜头</button><button className={`${buttonClass} border-lime-200 text-lime-700`} disabled={disabled || !track.prompt?.trim()} onClick={() => void perform('回填当前镜头到长视频生成流水台', async () => {
              await syncTracksToShortDrama([track], flow, 'merge'); setMessage(`镜头 ${index + 1} 已回填到长视频生成流水台`);
            })}><Clapperboard size={14} />回填到长视频生成流水台</button></div></article>)}</div>
          </div>}
        </>}
      </section>
    </main>
  );
};
export default ToonflowPage;

