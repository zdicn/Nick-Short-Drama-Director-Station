import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertCircle, CheckCircle2, Clapperboard, Download, FileSpreadsheet, Film,
  Loader2, Maximize2, Minimize2, Monitor, Play, RefreshCw, Sparkles, Trash2, Upload, Wand2,
} from 'lucide-react';
import { getApiBase } from './uiUtils';

type EngineModel = { value: string; label: string; max_duration: number };
type EngineInfo = {
  value: string;
  label: string;
  models: EngineModel[];
  min_duration: number;
  note: string;
};

type Row = {
  index: number;
  storyboard: string;
  storyboard_no: number | null;
  prompt: string;
  duration: number | null;
  duration_source: string;
  ok: boolean;
  issues: string[];
};

type Summary = { rows: number; blocked: number; blocked_indices: number[]; total_seconds: number };

type Shot = {
  index: number;
  storyboard: string;
  prompt: string;
  duration: number | null;
  status: string;
  external_id: string;
  video_path: string;
  error: string;
  detail?: string;
  note?: string;
  progress?: number;
};

type Project = {
  id: string;
  name: string;
  engine: string;
  model: string;
  ratio: string;
  created_at: number;
  shots: Shot[];
  counts: Record<string, number>;
};

const STATUS_LABEL: Record<string, string> = {
  not_created: '未创建',
  filling: '填写中',
  fill_failed: '填写失败',
  ready: '待提交',
  submitting: '提交中',
  submit_failed: '提交失败',
  generating: '生成中',
  generated: '已生成',
  missing: '节点已删',
};


type Props = { isActive?: boolean };

const ShortDramaFactoryPage: React.FC<Props> = ({ isActive = true }) => {
  const api = useMemo(() => getApiBase(), []);

  const [config, setConfig] = useState<{ engines: EngineInfo[]; ratios: string[] } | null>(null);
  const engine = 'local';
  const [model, setModel] = useState('seedance_v2.5');
  const [ratio, setRatio] = useState('9:16');
  const [firstFrame, setFirstFrame] = useState('auto');
  const [mode, setMode] = useState('reference');
  const [megapixels, setMegapixels] = useState(0.6);
  const [dragOver, setDragOver] = useState(false);
  const [refNames, setRefNames] = useState<string[]>([]);
  const [refFiles, setRefFiles] = useState<File[]>([]);
  const [refPaths, setRefPaths] = useState<string[]>([]);
  const [selectedShots, setSelectedShots] = useState<Record<string, number[]>>({});
  const [usePromptDuration] = useState(true);
  const [fixedDuration] = useState(5);

  const [text, setText] = useState('');
  const [rows, setRows] = useState<Row[]>([]);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [sourceName, setSourceName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const [projectName, setProjectName] = useState('短剧项目');
  const [projects, setProjects] = useState<Project[]>([]);
  const [engineStatus, setEngineStatus] = useState<Record<string, { ok: boolean; detail: string }>>({});
  const [dryRun, setDryRun] = useState(false);
  const [expandId, setExpandId] = useState('');
  const [loginOpen, setLoginOpen] = useState(false);
  const [vncSession, setVncSession] = useState(0);
  const [typeText, setTypeText] = useState('');
  const [typeBusy, setTypeBusy] = useState(false);
  const [browserFull, setBrowserFull] = useState(false);
  const browserBoxRef = useRef<HTMLDivElement | null>(null);

  const fileRef = useRef<HTMLInputElement | null>(null);
  const refInputRef = useRef<HTMLInputElement | null>(null);
  const refTokens = useMemo(() => {
    const found = new Set<string>();
    for (const match of text.matchAll(/@([^\s@，,。；;、:：（）()[\]]+)/g)) {
      const token = match[1].trim();
      if (token) found.add(token);
    }
    return found;
  }, [text]);

  const [mentionQuery, setMentionQuery] = useState<string | null>(null);
  const storyRef = useRef<HTMLTextAreaElement | null>(null);

  const syncMention = (value: string, caret: number | null) => {
    const position = caret ?? value.length;
    const before = value.slice(0, position);
    const match = before.match(/@([^\s@，,。；;、:：（）()[\]]*)$/);
    setMentionQuery(match ? match[1] : null);
  };

  const applyMention = (option: string) => {
    const textarea = storyRef.current;
    const current = textarea?.value ?? text;
    const caret = textarea?.selectionStart ?? current.length;
    const before = current.slice(0, caret);
    const match = before.match(/@([^\s@，,。；;、:：（）()[\]]*)$/);
    const start = match ? caret - match[0].length : caret;
    const next = current.slice(0, start) + '@' + option + current.slice(caret);
    setText(next);
    setMentionQuery(null);
    window.setTimeout(() => {
      const element = storyRef.current;
      if (element) {
        const position = start + option.length + 1;
        element.focus();
        element.setSelectionRange(position, position);
      }
    }, 0);
  };

  const mentionOptions = useMemo(() => {
    const names = refFiles.map((file, index) => {
      const name = (refNames[index] || file.name.replace(/\.[^.]+$/, '')).trim();
      return { label: `图${index + 1}`, value: name, index };
    });
    const query = mentionQuery;
    if (query === null) return [];
    return names.filter(
      (item) => item.value.includes(query) || item.label.includes(query) || String(item.index + 1) === query,
    );
  }, [mentionQuery, refFiles, refNames]);

  const refIsUsed = useCallback(
    (index: number, name?: string) =>
      refTokens.has(`图${index + 1}`) || (name ? refTokens.has(name) : false),
    [refTokens],
  );

  const engines = config?.engines || [];
  const currentEngine = engines.find((item) => item.value === 'local');
  const models = currentEngine?.models || [];

  const loadConfig = useCallback(async () => {
    try {
      const response = await fetch(`${api}/drama-factory/config`);
      if (!response.ok) return;
      const data = await response.json();
      setConfig({ engines: data.engines || [], ratios: data.ratios || [] });
      const local = (data.engines || []).find((e: EngineInfo) => e.value === 'local');
      if (local) setModel((value) => (local.models.some((m: EngineModel) => m.value === value) ? value : local.models[0].value));
      if (data.ratios?.length) setRatio((value) => (data.ratios.includes(value) ? value : data.ratios[0]));
    } catch {
      /* ignore */
    }
  }, [api]);

  const loadProjects = useCallback(async () => {
    try {
      const response = await fetch(`${api}/drama-factory/projects`);
      if (!response.ok) return;
      const data = await response.json();
      setProjects(data.projects || []);
    } catch {
      /* ignore */
    }
  }, [api]);

  const loadEngineStatus = useCallback(async () => {
    try {
      const response = await fetch(`${api}/drama-factory/engines/status`);
      if (!response.ok) return;
      const data = await response.json();
      setEngineStatus({ local: data.local, doubao: data.doubao });
    } catch {
      /* ignore */
    }
  }, [api]);

  useEffect(() => {
    void loadConfig();
  }, [loadConfig]);

  useEffect(() => {
    if (!isActive) return;
    void loadProjects();
    void loadEngineStatus();
    const timer = window.setInterval(() => { void loadProjects(); }, 3000);
    return () => window.clearInterval(timer);
  }, [isActive, loadProjects, loadEngineStatus]);

  useEffect(() => {
    if (!models.length) return;
    if (!models.some((item) => item.value === model)) setModel(models[0].value);
  }, [models, model]);

  const runSplit = async () => {
    if (!text.trim()) {
      setError('请先粘贴分镜脚本');
      return;
    }
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const response = await fetch(`${api}/drama-factory/split`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          text,
          engine,
          model,
          use_prompt_duration: usePromptDuration,
          fixed_duration: usePromptDuration ? null : fixedDuration,
        }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data?.detail || '拆分失败');
      setRows(data.rows || []);
      setSummary(data.summary || null);
      setSourceName('');
      if (!data.rows?.length) setError('没有识别到独占一行的「分镜001」标题');
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : '拆分失败');
    } finally {
      setBusy(false);
    }
  };

  const importFile = async (file: File) => {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const body = new FormData();
      body.append('file', file);
      const response = await fetch(
        `${api}/drama-factory/import?engine=${encodeURIComponent(engine)}&model=${encodeURIComponent(model)}`,
        { method: 'POST', body },
      );
      const data = await response.json();
      if (!response.ok) throw new Error(data?.detail || '导入失败');
      setRows(data.rows || []);
      setSummary(data.summary || null);
      setSourceName(data.filename || file.name);
      if (!usePromptDuration) {
        setRows((prev) => prev.map((row) => ({ ...row, duration: fixedDuration })));
      }
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : '导入失败');
    } finally {
      setBusy(false);
    }
  };

  const exportCsv = async () => {
    if (!rows.length) return;
    try {
      const response = await fetch(`${api}/drama-factory/export_csv`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ rows }),
      });
      const data = await response.json();
      const blob = new Blob(['\ufeff' + (data.csv || '')], { type: 'text/csv;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = `分镜脚本_${rows.length}行.csv`;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch {
      setError('导出失败');
    }
  };

  const createProject = async () => {
    if (!rows.length) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const response = await fetch(`${api}/drama-factory/projects`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: projectName || '短剧项目',
          engine,
          model,
          ratio,
          megapixels,
          mode,
          first_frame: firstFrame,
          duration_mode: usePromptDuration ? 'prompt' : 'fixed',
          fixed_duration: usePromptDuration ? null : fixedDuration,
          rows,
        }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data?.detail || '创建失败');
      if (refFiles.length && data?.id) {
        const form = new FormData();
        refFiles.slice(0, 9).forEach((file) => form.append('files', file));
        const upload = await fetch(`${api}/drama-factory/projects/${data.id}/references`, { method: 'POST', body: form });
        const uploaded = await upload.json().catch(() => ({}));
        if (!upload.ok) throw new Error(uploaded?.detail || '参考图上传失败');
        setRefPaths(uploaded.references || []);
        setRefNames(uploaded.names || []);
      }
      setNotice(`已创建项目「${data.name}」，共 ${data.shots?.length || 0} 个分镜`);
      await loadProjects();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : '创建失败');
    } finally {
      setBusy(false);
    }
  };

  const handleRun = async (projectId: string) => {
    setError('');
    setNotice('');
    try {
      const response = await fetch(`${api}/drama-factory/projects/${projectId}/run`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ dry_run: dryRun }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data?.detail || '启动失败');
      setExpandId(projectId);
      setNotice(dryRun ? '已开始演练（不会真正调用模型）' : '已开始生成，进度会实时更新');
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : '启动失败');
    }
  };

  const handleStop = async (projectId: string) => {
    await fetch(`${api}/drama-factory/projects/${projectId}/stop`, { method: 'POST' });
    setNotice('已请求停止，当前镜头完成后会停');
  };

  const handleDoubaoLogin = async () => {
    setError('');
    setNotice('');
    try {
      const response = await fetch(`${api}/login/start`, { method: 'POST' });
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data?.detail || '内置浏览器启动失败');
      }
      setLoginOpen(true);
      setVncSession((value) => value + 1);
      setNotice('在内置浏览器里打开 doubao.com/work 并登录，然后回本页点「诊断画布」');
      await loadEngineStatus();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : '打开内置浏览器失败');
    }
  };

  const toggleBrowserFull = async () => {
    const next = !browserFull;
    setBrowserFull(next);
    try {
      if (next) {
        if (browserBoxRef.current?.requestFullscreen) await browserBoxRef.current.requestFullscreen();
      } else if (document.fullscreenElement) {
        await document.exitFullscreen();
      }
    } catch {
      /* 浏览器拒绝全屏时，退回页面内放大 */
    }
  };

  useEffect(() => {
    const onFsChange = () => {
      if (!document.fullscreenElement) setBrowserFull(false);
    };
    document.addEventListener('fullscreenchange', onFsChange);
    return () => document.removeEventListener('fullscreenchange', onFsChange);
  }, []);

  useEffect(() => {
    if (!loginOpen || !browserFull) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') void toggleBrowserFull();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [loginOpen, browserFull]);

  const handleBrowserClose = async () => {
    if (!window.confirm('关闭内置浏览器并清除登录数据？登录态会一起清空。')) return;
    try {
      await fetch(`${api}/login/stop`, { method: 'POST' });
    } catch {
      /* ignore */
    }
    setLoginOpen(false);
    await loadEngineStatus();
    setNotice('内置浏览器已关闭，登录数据已清除');
  };

  const handleTypeText = async () => {
    const value = typeText.trim();
    if (!value) return;
    setTypeBusy(true);
    try {
      const response = await fetch(`${api}/login/type`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: value }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data?.detail || '发送失败');
      setTypeText('');
      setNotice('已把文字输入到浏览器当前光标处');
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : '发送失败');
    } finally {
      setTypeBusy(false);
    }
  };

  const removeProject = async (id: string) => {
    if (!window.confirm('删除这个项目？本机记录会被移除。')) return;
    await fetch(`${api}/drama-factory/projects/${id}`, { method: 'DELETE' });
    await loadProjects();
  };

  return (
    <div className="flex h-full flex-col gap-3 overflow-hidden p-4">
      {/* 页头 */}
      <section className="shrink-0 rounded-2xl border border-[#eadfce] bg-[#fffdf9] px-5 py-4">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <h2 className="flex items-center gap-2 text-2xl font-black text-[#3f3125]">
              <Clapperboard size={22} className="text-[#c48a00]" />
              批量生成模式
            </h2>
            <p className="mt-1.5 max-w-4xl text-sm leading-6 text-[#8f7b66]">
              分镜脚本 → 拆分校验 → 批量建任务 → 本地 H3 批量出片（文生 / 图生 / 全能参考）
            </p>
            <p className="mt-1 text-[11px] leading-5 text-[#a89680]">
              使用本机 ComfyUI 批量出片，不消耗豆包额度。分镜里的 @素材 会按首次出现顺序传给模型，没被引用的图片保留为备用；需要 Seedance 画质时，点右上角「打开内置浏览器」用插件。
            </p>
          </div>
          <div className="flex shrink-0 flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => void handleDoubaoLogin()}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#3f3125] bg-[#3f3125] px-3 py-2 text-xs font-black text-white hover:opacity-90"
            >
              <Monitor size={13} />
              打开内置浏览器
            </button>
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-3 text-[11px] text-[#8f7b66]">
            <span className="inline-flex items-center gap-1.5">
              <i className={`h-1.5 w-1.5 rounded-full ${engineStatus.local?.ok ? 'bg-emerald-500' : 'bg-red-500'}`} />
              本地引擎：{engineStatus.local?.detail || '未检测'}
            </span>
            <button
              type="button"
              onClick={() => void loadEngineStatus()}
              className="rounded-lg border border-[#e4d8c4] bg-white px-2 py-0.5 font-black text-[#6e6155] hover:bg-[#fffaf2]"
            >
              刷新状态
            </button>
          </div>
        </div>
      </section>

      <div className="grid min-h-0 flex-1 grid-cols-1 gap-3 xl:grid-cols-[minmax(0,1fr)_380px]">
        {/* 左列 */}
        <section className="custom-scrollbar flex min-h-0 flex-col gap-3 overflow-y-auto pr-1">
          {/* 01 导入 */}
          <div className="rounded-2xl border border-[#eadfce] bg-[#fffdf9] p-4">
            <h3 className="mb-2 flex items-center gap-2 text-sm font-black text-[#3f3125]">
              <Upload size={16} className="text-[#c48a00]" />01 导入分镜脚本
            </h3>
            <textarea
              ref={storyRef}
              value={text}
              onChange={(event) => {
                setText(event.target.value);
                syncMention(event.target.value, event.target.selectionStart);
              }}
              onKeyUp={(event) => syncMention(event.currentTarget.value, event.currentTarget.selectionStart)}
              onClick={(event) => syncMention(event.currentTarget.value, event.currentTarget.selectionStart)}
              onBlur={() => window.setTimeout(() => setMentionQuery(null), 150)}
              placeholder={'分镜001\n时长：5秒\n（这一镜的画面描述…）\n\n分镜002\n时长：5秒\n（…）'}
              className="h-40 w-full resize-none rounded-xl border border-[#e4d8c4] bg-[#fffaf2] p-3 font-mono text-xs leading-6 text-[#3f3125] outline-none"
            />
            {mentionQuery !== null && mentionOptions.length > 0 && (
              <div className="relative">
                <div className="absolute z-20 -mt-1 w-72 overflow-hidden rounded-xl border border-[#e4d8c4] bg-white shadow-lg">
                  <div className="border-b border-[#f0e6d6] px-2 py-1 text-[10px] text-[#8f7b66]">
                    选择素材（@{mentionQuery || '…'}）
                  </div>
                  <ul className="max-h-56 overflow-y-auto">
                    {mentionOptions.map((option) => (
                      <li key={`${option.index}-${option.value}`}>
                        <button
                          type="button"
                          onMouseDown={(event) => { event.preventDefault(); applyMention(option.value); }}
                          className="flex w-full items-center justify-between px-2 py-1.5 text-left text-[11px] hover:bg-[#fffaf2]"
                        >
                          <span className="font-black text-[#3f3125]">图{option.index + 1}</span>
                          <span className="truncate text-[#6e6155]">{option.value}</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              </div>
            )}
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => void runSplit()}
                disabled={busy}
                className="inline-flex items-center gap-1.5 rounded-xl border border-[#3f3125] bg-[#3f3125] px-3 py-2 text-xs font-black text-white hover:opacity-90 disabled:opacity-60"
              >
                {busy ? <Loader2 size={13} className="animate-spin" /> : <Wand2 size={13} />}
                拆分并预览
              </button>
              <button
                type="button"
                onClick={() => fileRef.current?.click()}
                disabled={busy}
                className="inline-flex items-center gap-1.5 rounded-xl border border-[#e4d8c4] bg-white px-3 py-2 text-xs font-black text-[#3f3125] hover:bg-[#fffaf2] disabled:opacity-60"
              >
                <FileSpreadsheet size={13} />导入 CSV / TSV
              </button>
              <button
                type="button"
                onClick={() => void exportCsv()}
                disabled={!rows.length}
                className="inline-flex items-center gap-1.5 rounded-xl border border-[#e4d8c4] bg-white px-3 py-2 text-xs font-black text-[#3f3125] hover:bg-[#fffaf2] disabled:opacity-40"
              >
                <Download size={13} />导出 CSV
              </button>
              <button
                type="button"
                onClick={() => { setText(''); setRows([]); setSummary(null); setSourceName(''); setError(''); }}
                className="rounded-xl border border-[#e4d8c4] bg-white px-3 py-2 text-xs font-black text-[#6e6155] hover:bg-[#fffaf2]"
              >
                清空
              </button>
              <input
                ref={fileRef}
                type="file"
                accept=".csv,.tsv,.txt,text/csv,text/plain"
                className="hidden"
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  event.target.value = '';
                  if (file) void importFile(file);
                }}
              />
            </div>

            {error && (
              <div className="mt-3 flex items-start gap-2 rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-xs leading-5 text-red-700">
                <AlertCircle size={14} className="mt-0.5 shrink-0" />
                <span className="break-all">{error}</span>
              </div>
            )}
            {notice && !error && (
              <div className="mt-3 flex items-center gap-2 rounded-xl border border-emerald-100 bg-emerald-50 px-3 py-2 text-xs text-emerald-700">
                <CheckCircle2 size={14} />{notice}
              </div>
            )}

            <div
              className={`mt-3 rounded-xl border-2 border-dashed p-3 transition ${
                dragOver ? 'border-[#c48a00] bg-[#fff7e6]' : 'border-[#d9cbb6] bg-[#fffaf2]'
              }`}
              onDragOver={(event) => { event.preventDefault(); setDragOver(true); }}
              onDragLeave={() => setDragOver(false)}
              onDrop={(event) => {
                event.preventDefault();
                setDragOver(false);
                const dropped = Array.from(event.dataTransfer.files || []).filter((f) => f.type.startsWith('image/'));
                if (dropped.length) {
                  setRefFiles(dropped.slice(0, 9));
                  setRefNames(dropped.slice(0, 9).map((f) => f.name.replace(/\.[^.]+$/, '')));
                }
              }}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <span className="text-[11px] font-black text-[#6e6155]">参考图（最多 9 张）</span>
                  <span className="ml-2 text-[10px] text-[#8f7b66]">点击选择或直接拖入 · 文件名就是 @素材名</span>
                </div>
                <div className="flex items-center gap-2">
                  <span className="text-[10px] text-[#8f7b66]">{refFiles.length}/9</span>
                  <button
                    type="button"
                    onClick={() => refInputRef.current?.click()}
                    className="rounded-lg border border-[#3f3125] bg-[#3f3125] px-2.5 py-1 text-[11px] font-black text-white hover:opacity-90"
                  >
                    选择图片
                  </button>
                  {refFiles.length > 0 && (
                    <button
                      type="button"
                      onClick={() => { setRefFiles([]); setRefPaths([]); setRefNames([]); }}
                      className="rounded-lg border border-[#e4d8c4] bg-white px-2 py-1 text-[11px] font-black text-[#6e6155] hover:bg-[#fffdf9]"
                    >
                      清空
                    </button>
                  )}
                </div>
              </div>
              <input
                ref={refInputRef}
                type="file"
                accept="image/*"
                multiple
                className="hidden"
                onChange={(event) => {
                  const picked = Array.from(event.target.files || []).filter((f) => f.type.startsWith('image/')).slice(0, 9);
                  event.target.value = '';
                  setRefFiles(picked);
                  setRefNames(picked.map((f) => f.name.replace(/\.[^.]+$/, '')));
                }}
              />
              <div className="mt-2 grid grid-cols-3 gap-2 sm:grid-cols-5 lg:grid-cols-9">
                {Array.from({ length: 9 }).map((_, index) => {
                  const file = refFiles[index];
                  return (
                    (() => {
                      const used = file ? refIsUsed(index, refNames[index]) : false;
                      return (
                        <div
                          key={index}
                          className={`flex aspect-square flex-col items-center justify-center rounded-lg border px-1 text-center text-[9px] leading-3 ${
                            !file
                              ? 'border-dashed border-[#d9cbb6] bg-white/40 text-[#b8a894]'
                              : used
                                ? 'border-[#c48a00] bg-white text-[#3f3125]'
                                : 'border-[#cdd7c5] bg-[#f6faf4] text-[#5f7a55]'
                          }`}
                          title={file ? `${file.name}${used ? '（已引用）' : '（备用参考图）'}` : `空位 ${index + 1}`}
                        >
                          <span className="font-black">图{index + 1}</span>
                          <span className="mt-0.5 line-clamp-2 break-all">
                            {file ? (refNames[index] || file.name) : '拖入'}
                          </span>
                          {file && (
                            <span className={`mt-0.5 rounded px-1 text-[8px] ${used ? 'bg-[#fdf0d2] text-[#8a6100]' : 'bg-[#e7f0e2] text-[#4c6b41]'}`}>
                              {used ? '已引用' : '备用'}
                            </span>
                          )}
                        </div>
                      );
                    })()
                  );
                })}
              </div>
              {refPaths.length > 0 && (
                <p className="mt-1 text-[10px] text-emerald-700">已上传 {refPaths.length} 张到项目</p>
              )}
              {refFiles.length > 0 && (
                <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[10px]">
                  <span className="text-[#8f7b66]">引用写法：</span>
                  {refFiles.map((file, index) => {
                    const name = refNames[index] || file.name.replace(/\.[^.]+$/, '');
                    const used = refIsUsed(index, name);
                    return (
                      <span
                        key={`${file.name}-${index}`}
                        className={`rounded-full border px-1.5 py-0.5 ${
                          used ? 'border-[#c48a00] bg-[#fdf0d2] text-[#8a6100]' : 'border-[#cdd7c5] bg-[#f6faf4] text-[#5f7a55]'
                        }`}
                      >
                        @图{index + 1} / @{name}
                      </span>
                    );
                  })}
                </div>
              )}
              {refFiles.length > 0 && (
                <p className="mt-1 text-[10px] leading-4 text-[#8f7b66]">
                  只有被 @ 引用的图会传给模型（按首次出现顺序）；没被引用的留作备用，随时可加进分镜。
                </p>
              )}
            </div>

            {summary && (
              <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 rounded-xl border border-[#e4d8c4] bg-[#fffaf2] px-3 py-2 text-[11px] text-[#6e6155]">
                <span>共 <b className="text-[#3f3125]">{summary.rows}</b> 行</span>
                <span className={summary.blocked ? 'text-red-600' : 'text-emerald-700'}>
                  {summary.blocked ? `${summary.blocked} 行需修正` : '全部通过校验'}
                </span>
                <span>总时长 <b className="text-[#3f3125]">{summary.total_seconds}</b> 秒</span>
                {sourceName && <span>来源：{sourceName}</span>}
              </div>
            )}
          </div>

          {/* 02 参数 */}
          <div className="rounded-2xl border border-[#eadfce] bg-[#fffdf9] p-4">
            <h3 className="mb-2 flex items-center gap-2 text-sm font-black text-[#3f3125]">
              <Sparkles size={16} className="text-[#c48a00]" />02 生成模式、比例和分辨率
            </h3>
            <div className="grid gap-3 sm:grid-cols-3">
              <label className="flex flex-col gap-1.5">
                <span className="text-[11px] text-[#6e6155]">生成模式</span>
                <select
                  value={mode}
                  onChange={(event) => setMode(event.target.value)}
                  className="rounded-xl border border-[#e4d8c4] bg-[#fffaf2] px-3 py-2.5 text-sm text-[#3f3125] outline-none"
                >
                  <option value="text">文生视频</option>
                  <option value="image">图生视频（首帧）</option>
                  <option value="reference">全能参考（文武双全高阶版）</option>
                </select>
              </label>
              <label className="flex flex-col gap-1.5">
                <span className="text-[11px] text-[#6e6155]">画面比例</span>
                <select
                  value={ratio}
                  onChange={(event) => setRatio(event.target.value)}
                  className="rounded-xl border border-[#e4d8c4] bg-[#fffaf2] px-3 py-2.5 text-sm text-[#3f3125] outline-none"
                >
                  {(config?.ratios || ['9:16']).map((item) => (
                    <option key={item} value={item}>{item}</option>
                  ))}
                </select>
              </label>
              <label className="flex flex-col gap-1.5">
                <span className="flex items-center justify-between text-[11px] text-[#6e6155]">
                  <span>分辨率</span>
                  <b className="text-[13px] text-[#3f3125]">{megapixels.toFixed(1)} MP</b>
                </span>
                <div className="rounded-xl border border-[#e4d8c4] bg-[#fffaf2] px-3 py-2">
                  <input
                    type="range"
                    min={0.5}
                    max={1.5}
                    step={0.1}
                    value={megapixels}
                    onChange={(event) => setMegapixels(Number(event.target.value))}
                    className="w-full accent-[#c48a00]"
                  />
                  <div className="mt-1 flex justify-between text-[9px] text-[#a89680]">
                    <span>0.5 快</span>
                    <span>1.0 标准</span>
                    <span>1.5 高清</span>
                  </div>
                </div>
              </label>
              {mode === 'image' && (
                <label className="flex flex-col gap-1.5">
                  <span className="text-[11px] text-[#6e6155]">首帧来源</span>
                  <select
                    value={firstFrame}
                    onChange={(event) => setFirstFrame(event.target.value)}
                    className="rounded-xl border border-[#e4d8c4] bg-[#fffaf2] px-3 py-2.5 text-sm text-[#3f3125] outline-none"
                  >
                    <option value="auto">没有图时自动生成（Qwen）</option>
                    <option value="text">没有图就退回文生视频</option>
                  </select>
                </label>
              )}
            </div>
            <p className="mt-2 text-[10px] leading-4 text-[#8f7b66]">
              {mode === 'text' && '文生视频：只用提示词生成，最快；分镜里的 @素材 会被忽略。'}
              {mode === 'image' && '图生视频：用第 1 张参考图（或 @引用的第一张）做首帧；没有图时按「首帧来源」处理。'}
              {mode === 'reference' && '全能参考：把分镜里 @引用的图按顺序送给模型，最多 9 张；没引用的留作备用。'}
              {' '}时长固定读分镜里的「时长：N秒」，会自动吸附到 5 / 10 / 15 秒。
            </p>
          </div>

          {/* 03 批量 */}
          <div className="rounded-2xl border border-[#eadfce] bg-[#fffdf9] p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="flex items-center gap-2 text-sm font-black text-[#3f3125]">
                <Play size={16} className="text-[#c48a00]" />03 建任务与批量生成
              </h3>
              <div className="flex items-center gap-2">
                <input
                  value={projectName}
                  onChange={(event) => setProjectName(event.target.value)}
                  placeholder="项目名"
                  className="w-36 rounded-lg border border-[#e4d8c4] bg-[#fffaf2] px-2 py-1.5 text-xs text-[#3f3125] outline-none"
                />
                <button
                  type="button"
                  onClick={() => void createProject()}
                  disabled={busy || !rows.length || Boolean(summary?.blocked)}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-[#3f3125] bg-[#3f3125] px-3 py-2 text-xs font-black text-white hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <Clapperboard size={13} />创建任务
                </button>
              </div>
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <label className="inline-flex items-center gap-1.5 text-[11px] text-[#6e6155]">
                <input type="checkbox" checked={dryRun} onChange={(event) => setDryRun(event.target.checked)} className="h-3.5 w-3.5" />
                演练模式（不调用模型）
              </label>
            </div>

            <p className="mt-1.5 text-[11px] leading-5 text-[#8f7b66]">
              创建后按「分镜 → 提交本地队列 → 轮询进度 → 下载命名」串行执行；每步都会落盘，刷新不丢进度。
            </p>
            {rows.length > 0 && (
              <div className="custom-scrollbar mt-2 max-h-72 overflow-y-auto rounded-xl border border-[#e4d8c4]">
                <table className="w-full border-collapse text-[11px]">
                  <thead className="sticky top-0 bg-[#f8f3eb] text-[#6e6155]">
                    <tr>
                      <th className="px-2 py-1.5 text-left">行</th>
                      <th className="px-2 py-1.5 text-left">分镜</th>
                      <th className="px-2 py-1.5 text-left">时长</th>
                      <th className="px-2 py-1.5 text-left">校验</th>
                      <th className="px-2 py-1.5 text-left">提示词预览</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row) => (
                      <tr key={row.index} className={row.ok ? 'border-t border-[#eee4d2]' : 'border-t border-[#eee4d2] bg-red-50/60'}>
                        <td className="px-2 py-1.5 text-[#8f7b66]">{row.index + 1}</td>
                        <td className="whitespace-nowrap px-2 py-1.5 text-[#3f3125]">{row.storyboard}</td>
                        <td className="whitespace-nowrap px-2 py-1.5 text-[#3f3125]">{row.duration ?? '—'}s</td>
                        <td className="px-2 py-1.5">
                          {row.ok ? (
                            <span className="text-emerald-700">通过</span>
                          ) : (
                            <span className="text-red-600">{row.issues.join('；')}</span>
                          )}
                        </td>
                        <td className="max-w-[380px] truncate px-2 py-1.5 text-[#6e6155]" title={row.prompt}>
                          {row.prompt.replace(/\s+/g, ' ').slice(0, 60)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </section>

        {/* 右列：项目与下载 */}
        <aside className="flex min-h-0 flex-col gap-3">
          <div className="flex min-h-0 flex-1 flex-col rounded-2xl border border-[#eadfce] bg-[#fffdf9] p-3">
            <div className="mb-2 flex items-center justify-between">
              <h3 className="flex items-center gap-2 text-sm font-black text-[#3f3125]">
                <Film size={16} className="text-[#c48a00]" />任务与下载
              </h3>
              <button
                type="button"
                onClick={() => void loadProjects()}
                className="inline-flex items-center gap-1 rounded-lg border border-[#e4d8c4] bg-white px-2 py-1 text-[11px] font-black text-[#6e6155] hover:bg-[#fffaf2]"
              >
                <RefreshCw size={12} />刷新
              </button>
            </div>

            <div className="custom-scrollbar flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto pr-1">
              {projects.length === 0 && (
                <div className="rounded-xl bg-[#fffaf2] p-4 text-center text-xs text-[#8f7b66]">
                  还没有项目，先在左边拆分分镜并「创建任务」。
                </div>
              )}
              {projects.map((project) => (
                <div key={project.id} className="rounded-xl border border-[#eadfce] bg-[#fffdf9] p-3">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="truncate text-xs font-black text-[#3f3125]">{project.name}</div>
                      <div className="mt-0.5 text-[10px] text-[#8f7b66]">
                        {project.engine === 'doubao' ? '豆包' : '本地'} · {project.model} · {project.ratio} · {project.shots.length} 个分镜
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => void removeProject(project.id)}
                      className="shrink-0 rounded-lg border border-[#e4d8c4] bg-white px-1.5 py-1 text-[10px] text-[#6e6155] hover:bg-[#fffaf2]"
                      title="删除项目"
                    >
                      <Trash2 size={11} />
                    </button>
                  </div>
                  <div className="mt-2 flex flex-wrap items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => void handleRun(project.id)}
                      className="inline-flex items-center gap-1 rounded-lg border border-[#3f3125] bg-[#3f3125] px-2 py-1 text-[10px] font-black text-white hover:opacity-90"
                    >
                      <Play size={10} />开始生成
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleStop(project.id)}
                      className="rounded-lg border border-[#e4d8c4] bg-white px-2 py-1 text-[10px] font-black text-[#6e6155] hover:bg-[#fffaf2]"
                    >
                      停止
                    </button>
                    <button
                      type="button"
                      onClick={() => setExpandId(expandId === project.id ? '' : project.id)}
                      className="rounded-lg border border-[#e4d8c4] bg-white px-2 py-1 text-[10px] font-black text-[#6e6155] hover:bg-[#fffaf2]"
                    >
                      {expandId === project.id ? '收起' : '分镜进度'}
                    </button>
                  </div>
                  {expandId === project.id && (
                    <div className="mt-2 max-h-56 overflow-y-auto rounded-lg border border-[#e4d8c4]">
                      <table className="w-full text-[10px]">
                        <tbody>
                          {project.shots.map((shot) => {
                            const done = shot.status === 'generated';
                            const picked = (selectedShots[project.id] || []).includes(shot.index);
                            return (
                              <tr key={shot.index} className="border-b border-[#eee4d2] last:border-0">
                                <td className="px-1 py-1">
                                  <input
                                    type="checkbox"
                                    disabled={!done}
                                    checked={picked}
                                    onChange={() => {
                                      setSelectedShots((prev) => {
                                        const list = prev[project.id] || [];
                                        const next = picked ? list.filter((i) => i !== shot.index) : [...list, shot.index];
                                        return { ...prev, [project.id]: next };
                                      });
                                    }}
                                    className="h-3 w-3"
                                  />
                                </td>
                                <td className="whitespace-nowrap px-1.5 py-1 text-[#3f3125]">{shot.storyboard}</td>
                                <td className="whitespace-nowrap px-1.5 py-1 text-[#6e6155]">
                                  {STATUS_LABEL[shot.status] || shot.status}
                                  {typeof shot.progress === 'number' && shot.status === 'generating' ? ` ${Math.round(shot.progress)}%` : ''}
                                </td>
                                <td className="px-1.5 py-1 text-[#8f7b66]">
                                  {(shot.error || shot.detail || '').slice(0, 32)}
                                </td>
                                <td className="px-1 py-1">
                                  {done && (
                                    <a
                                      href={`${api}/drama-factory/projects/${project.id}/shots/${shot.index}/file`}
                                      className="rounded border border-[#e4d8c4] bg-white px-1 py-0.5 text-[9px] font-black text-[#3f3125] no-underline hover:bg-[#fffaf2]"
                                    >
                                      下载
                                    </a>
                                  )}
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                      <div className="flex flex-wrap items-center gap-1.5 border-t border-[#e4d8c4] bg-[#fffaf2] px-2 py-1.5">
                        <button
                          type="button"
                          onClick={() => {
                            const done = project.shots.filter((s) => s.status === 'generated').map((s) => s.index);
                            setSelectedShots((prev) => ({ ...prev, [project.id]: done }));
                          }}
                          className="rounded border border-[#e4d8c4] bg-white px-1.5 py-0.5 text-[9px] font-black text-[#6e6155] hover:bg-[#fffdf9]"
                        >
                          全选已生成
                        </button>
                        <button
                          type="button"
                          onClick={() => setSelectedShots((prev) => ({ ...prev, [project.id]: [] }))}
                          className="rounded border border-[#e4d8c4] bg-white px-1.5 py-0.5 text-[9px] font-black text-[#6e6155] hover:bg-[#fffdf9]"
                        >
                          清空选择
                        </button>
                        <a
                          href={`${api}/drama-factory/projects/${project.id}/zip${
                            (selectedShots[project.id] || []).length
                              ? `?indices=${(selectedShots[project.id] || []).join(',')}`
                              : ''
                          }`}
                          className="rounded border border-[#3f3125] bg-[#3f3125] px-1.5 py-0.5 text-[9px] font-black text-white no-underline hover:opacity-90"
                        >
                          打包 ZIP（{(selectedShots[project.id] || []).length || project.shots.filter((s) => s.status === 'generated').length} 个）
                        </a>
                      </div>
                    </div>
                  )}
                  <div className="mt-2 flex flex-wrap gap-1.5 text-[10px]">
                    {Object.entries(project.counts || {}).map(([status, count]) => (
                      <span key={status} className="rounded-full border border-[#e4d8c4] bg-[#fffaf2] px-2 py-0.5 text-[#6e6155]">
                        {STATUS_LABEL[status] || status} {count}
                      </span>
                    ))}
                  </div>
                </div>
              ))}
            </div>

            <div className="mt-2 shrink-0 rounded-lg bg-[#fffaf2] px-2 py-1.5 text-[10px] leading-4 text-[#8f7b66]">
              生成完成后可按分镜号单独下载，或勾选后打包成 ZIP（文件名：分镜001.mp4 / 分镜002.mp4 …）。
            </div>
          </div>
        </aside>
      </div>

      {loginOpen && (
        <div className={`fixed inset-0 z-50 flex items-center justify-center bg-black/50 ${browserFull ? 'p-0' : 'p-3'}`}>
          <div
            ref={browserBoxRef}
            className={`flex flex-col overflow-hidden bg-[#fffdf9] shadow-xl ${
              browserFull
                ? 'h-screen w-screen rounded-none border-0'
                : 'h-[88vh] w-[94vw] max-w-[1280px] rounded-2xl border border-[#e4d8c4]'
            }`}
          >
            <div className={`flex flex-wrap items-center justify-between gap-2 border-b border-[#e4d8c4] px-4 ${browserFull ? 'py-1.5' : 'py-2.5'}`}>
              <div className="flex items-center gap-2">
                <span className="text-sm font-black text-[#3f3125]">内置浏览器 · 登录豆包</span>
                {!browserFull && (
                  <span className="text-[10px] text-[#8f7b66]">登录态只存内存盘，关闭即清除</span>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => void toggleBrowserFull()}
                  title={browserFull ? '退出全屏（Esc）' : '放大到全屏'}
                  className="inline-flex items-center gap-1 rounded-lg border border-[#e4d8c4] bg-white px-2 py-1 text-[11px] font-black text-[#3f3125] hover:bg-[#fffaf2]"
                >
                  {browserFull ? <Minimize2 size={12} /> : <Maximize2 size={12} />}
                  {browserFull ? '退出全屏' : '全屏'}
                </button>
                <button
                  type="button"
                  onClick={() => setVncSession((value) => value + 1)}
                  className="rounded-lg border border-[#e4d8c4] bg-white px-2 py-1 text-[11px] font-black text-[#6e6155] hover:bg-[#fffaf2]"
                >
                  刷新画面
                </button>
                <button
                  type="button"
                  onClick={() => void handleBrowserClose()}
                  className="rounded-lg border border-[#e6c3bd] bg-[#fdf2f0] px-2 py-1 text-[11px] font-black text-[#a33a25] hover:bg-[#fbe6e2]"
                >
                  关闭并清除数据
                </button>
                <button
                  type="button"
                  onClick={() => setLoginOpen(false)}
                  className="rounded-lg border border-[#e4d8c4] bg-white px-2 py-1 text-[11px] font-black text-[#6e6155] hover:bg-[#fffaf2]"
                >
                  收起
                </button>
                <button
                  type="button"
                  onClick={() => void loadEngineStatus()}
                  className="rounded-lg border border-[#3f3125] bg-[#3f3125] px-2 py-1 text-[11px] font-black text-white hover:opacity-90"
                >
                  已登录，检查状态
                </button>
              </div>
            </div>
            <iframe
              key={vncSession}
              title="内置浏览器"
              src={`${api}/login/novnc/vnc.html?autoconnect=1&reconnect=1&reconnect_delay=1500&resize=scale&path=/login/ws`}
              className="min-h-0 w-full flex-1 border-0 bg-black"
            />
            <div className="border-t border-[#e4d8c4] px-4 py-2">
              <div className="flex items-center gap-2">
                <input
                  value={typeText}
                  onChange={(event) => setTypeText(event.target.value)}
                  onKeyDown={(event) => { if (event.key === 'Enter') void handleTypeText(); }}
                  placeholder="中文输不进浏览器时，在这里打字，回车直接输入到浏览器光标处"
                  className="min-w-0 flex-1 rounded-lg border border-[#e4d8c4] bg-[#fffaf2] px-2 py-1.5 text-[11px] text-[#3f3125] outline-none"
                />
                <button
                  type="button"
                  disabled={typeBusy || !typeText.trim()}
                  onClick={() => void handleTypeText()}
                  className="shrink-0 rounded-lg border border-[#3f3125] bg-[#3f3125] px-3 py-1.5 text-[11px] font-black text-white hover:opacity-90 disabled:opacity-40"
                >
                  {typeBusy ? '发送中…' : '输入到浏览器'}
                </button>
              </div>
              {!browserFull && (
                <p className="mt-1 text-[10px] leading-4 text-[#8f7b66]">
                  用法：先在远程浏览器里点一下输入框，再在这里打字回车；剪贴板已支持 Ctrl+V 双向粘贴。
                </p>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

export default ShortDramaFactoryPage;

