import React, { useEffect, useRef, useState } from 'react';
import { AlertCircle, AlertTriangle, Download, AudioLines, BookOpen, CheckCircle2, Clapperboard, Film, HelpCircle, Home, ImagePlus, KeyRound, Layers3, MonitorPlay, Save, Scissors, ScanFace, Settings2, Sparkles, Eye, EyeOff, Wand2, Move3d, UserRound, Maximize2, Shirt, ChevronsLeft, ChevronsRight } from 'lucide-react';
import DraftStoragePanel from './DraftStoragePanel';
import SidebarBrand from './SidebarBrand';

interface SidebarProps {
  activeTab: string;
  onTabChange: (tabId: string) => void;
}

type NavItem = {
  id: string;
  label: string;
  icon: React.ElementType;
  disabled?: boolean;
  visible?: boolean;
  badge?: string;
  disabledReason?: string;
  accent?: boolean;
  // 会员区整组禁用时，单独放开这一项（例如新上线的非会员功能）
  bypassGroupDisabled?: boolean;
};

type NavGroup = {
  title: string;
  disabledReason?: string;
  // 仅作标签展示（例如「Pix会员专区」），不影响点击
  badge?: string;
  items: NavItem[];
};

const getApiBase = () => {
  const hostname = window.location.hostname;
  const protocol = window.location.protocol;
  if (hostname === 'localhost' || hostname === '127.0.0.1') return 'http://localhost:8000';
  if (hostname.includes('container.x-gpu.com')) return `${protocol}//${hostname.replace('-5173', '-8000')}`;
  return `http://${hostname}:8000`;
};

const Sidebar: React.FC<SidebarProps> = ({ activeTab, onTabChange }) => {
  const [restartState, setRestartState] = useState<'idle' | 'restarting' | 'success' | 'error'>('idle');
  const [restartProgress, setRestartProgress] = useState(0);
  const [restartMessage, setRestartMessage] = useState<string>('');
  const [showRestartWarning, setShowRestartWarning] = useState(false);
  const [showOptimizerSettings, setShowOptimizerSettings] = useState(false);
  const [optimizerApiKey, setOptimizerApiKey] = useState('');
  const [optimizerAppId, setOptimizerAppId] = useState('2089252473927196673');
  const [optimizerModel, setOptimizerModel] = useState('openai/gpt-5.6-sol');
  const [optimizerLanguage, setOptimizerLanguage] = useState('中文');
  const [optimizerHasKey, setOptimizerHasKey] = useState(false);
  const [optimizerSaving, setOptimizerSaving] = useState(false);
  const [optimizerMessage, setOptimizerMessage] = useState('');
  const [showOptimizerKey, setShowOptimizerKey] = useState(false);
  const pollTimerRef = useRef<number | null>(null);

  const clearPollTimer = () => {
    if (pollTimerRef.current !== null) {
      window.clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  };

  useEffect(() => {
    return () => clearPollTimer();
  }, []);

  useEffect(() => {
    if (!showOptimizerSettings) return;
    fetch(`${getApiBase()}/prompt_optimizer/config`, { cache: 'no-store' })
      .then(async (response) => {
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || '读取设置失败');
        setOptimizerHasKey(Boolean(data.has_api_key));
        setOptimizerAppId(String(data.app_id || '2089252473927196673'));
        setOptimizerModel(String(data.model || 'openai/gpt-5.6-sol'));
        setOptimizerLanguage(String(data.output_language || '中文'));
        setOptimizerMessage('');
      })
      .catch((error) => setOptimizerMessage(error instanceof Error ? error.message : '读取设置失败'));
  }, [showOptimizerSettings]);

  const saveOptimizerSettings = async () => {
    setOptimizerSaving(true);
    setOptimizerMessage('');
    try {
      const payload: Record<string, string> = { model: optimizerModel.trim(), output_language: optimizerLanguage };
      if (optimizerAppId.trim()) payload.app_id = optimizerAppId.trim();
      if (optimizerApiKey.trim()) payload.api_key = optimizerApiKey.trim();
      const response = await fetch(`${getApiBase()}/prompt_optimizer/config`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || '保存失败');
      setOptimizerHasKey(Boolean(data.has_api_key));
      setOptimizerAppId(String(data.app_id || optimizerAppId));
      setOptimizerApiKey('');
      setOptimizerMessage('提示词优化设置已保存');
      window.dispatchEvent(new Event('prompt-optimizer-config-updated'));
    } catch (error) {
      setOptimizerMessage(error instanceof Error ? error.message : '保存失败');
    } finally {
      setOptimizerSaving(false);
    }
  };

  const clearOptimizerApiKey = async () => {
    setOptimizerSaving(true);
    try {
      const response = await fetch(`${getApiBase()}/prompt_optimizer/config`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ api_key: '' }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || '清除失败');
      setOptimizerHasKey(Boolean(data.has_api_key));
      setOptimizerAppId(String(data.app_id || optimizerAppId));
      setOptimizerApiKey('');
      setOptimizerMessage('API Key 已清除');
      window.dispatchEvent(new Event('prompt-optimizer-config-updated'));
    } catch (error) {
      setOptimizerMessage(error instanceof Error ? error.message : '清除失败');
    } finally {
      setOptimizerSaving(false);
    }
  };

  const pollComfyHealth = async (attempt: number) => {
    const maxAttempts = 24;
    try {
      const response = await fetch(`${getApiBase()}/health`, {
        cache: 'no-store',
      });
      const data = await response.json();
      if (response.ok && data.status === 'ok' && data.comfyui === 'connected') {
        clearPollTimer();
        setRestartProgress(100);
        setRestartState('success');
        setRestartMessage('ComfyUI 已恢复，可以继续生成任务。');
        return;
      }
    } catch (error) {
      console.debug('Waiting for ComfyUI:', error);
    }

    if (attempt >= maxAttempts) {
      clearPollTimer();
      setRestartState('error');
      setRestartMessage('等待 ComfyUI 恢复超时，请检查 8188 端口和日志。');
      return;
    }

    setRestartProgress(Math.min(95, 20 + Math.round(((attempt + 1) / maxAttempts) * 75)));
    pollTimerRef.current = window.setTimeout(() => {
      void pollComfyHealth(attempt + 1);
    }, 2500);
  };

  const handleRestartEngine = () => {
    if (restartState === 'restarting') return;
    setShowRestartWarning(true);
  };

  const confirmRestartEngine = async () => {
    setShowRestartWarning(false);
    clearPollTimer();
    setRestartState('restarting');
    setRestartProgress(8);
    setRestartMessage('正在发送 ComfyUI 重启指令...');
    try {
      const response = await fetch(`${getApiBase()}/restart_engine`, { method: 'POST' });
      const data = await response.json();
      if (response.ok && data.status === 'success') {
        setRestartProgress(20);
        setRestartMessage('重启指令已发送，正在等待 ComfyUI 恢复...');
        void pollComfyHealth(0);
      } else {
        setRestartState('error');
        setRestartMessage(data.message || 'ComfyUI 重启失败');
      }
    } catch (error) {
      console.error('Restart error:', error);
      setRestartState('error');
      setRestartMessage('无法连接到后端服务，请检查后台是否已启动');
    }
  };

  const navGroups: NavGroup[] = [
    {
      title: 'AI 视频生成',
      items: [
        { id: 'text-video', label: '文生视频', icon: Sparkles },
        { id: 'image-video', label: '图生视频', icon: ImagePlus },
        { id: 'start-end-video', label: '首尾帧视频', icon: Clapperboard },
        { id: 'reference-video', label: '全能参考生视频（双采版）', icon: Layers3 },
        { id: 'single-reference-video', label: '全能参考生视频（单采版）', icon: Layers3 },
        { id: 'reference-video-new', label: '全能参考生视频（新）', icon: Layers3, visible: false },
        { id: 'director-r2v', label: '导演台', icon: Wand2 },
        { id: 'minimax-video-edit', label: 'Minimax视频编辑', icon: Scissors },
        { id: 'minute-long-video-workbench', label: '一分钟长视频工作台', icon: Clapperboard },
        { id: 'integrated-video', label: '整合版（分块放大）', icon: Layers3 },
        { id: 'toonflow', label: 'Pix短剧工作台', icon: Film },
        { id: 'prompt-tutorial', label: '提示词书写教程', icon: BookOpen },
      ],
    },
    {
      title: '进阶工作区',
      disabledReason: 'Pix会员专属区',
      // 会员专区：不显示任何标识，功能保持可点击。
      // 如需整组再次禁用，给这个分组加上 disabledReason 字段即可。
      items: [
        { id: 'advanced-reference-video', label: '全能参考生视频（高阶版）', icon: Layers3 },
        { id: 'wuxi-reference-video', label: '全能参考（文武双全高阶版）', icon: Layers3, accent: true },
        { id: 'short-commerce', label: '短时长带货口播', icon: Sparkles },
        { id: 'audio-driven-director', label: '音频驱动数字人导演台', icon: AudioLines },
        { id: 'motion-transfer', label: '动作迁移', icon: Move3d },
        { id: 'role-replacement', label: '角色替换', icon: UserRound },
        { id: 'editor', label: '数字人口播 MV长视频', icon: MonitorPlay },
        { id: 'digital-human-mv', label: '数字人口播 MV短视频', icon: Film },
        { id: 'infinite-digital-human', label: '超级无限时长数字人口播', icon: AudioLines },
        { id: 'short-drama-workbench', label: '长视频生成流水台', icon: Clapperboard },
      ],
    },
    {
      title: '音频类',
      items: [
        { id: 'audio-clone', label: '音频克隆', icon: AudioLines },
      ],
    },
    {
      title: '图像类',
      items: [
        { id: 'settings', label: '闭源模型图像工作区', icon: ImagePlus },
        { id: 'open-source-image', label: '开源模型图像工作区', icon: ImagePlus },
        { id: 'image-upscale', label: '图像高清放大', icon: Maximize2 },
        { id: 'face-swap', label: '视频图像换脸', icon: ScanFace },
        { id: 'pose-editor', label: '人物姿势编辑(单人)', icon: Move3d },
        { id: 'pose-editor-dual', label: '人物姿势编辑（双人）', icon: Move3d },
        { id: 'character-three-view', label: '角色三视图生成', icon: UserRound },
        { id: 'character-four-view', label: '角色四视图生成', icon: UserRound },
        { id: 'pose-costume', label: '选姿势 · 选服装 · 一键生成', icon: Shirt },
      ],
    },
    {
      title: '工具箱',
      items: [
        { id: 'video-download', label: '任意视频下载', icon: Download },
        { id: 'drama-factory', label: '批量生成模式', icon: Clapperboard },
      ],
    },
    {
      title: '系统',
      items: [
        { id: 'about', label: '工作室介绍及代理网站加盟', icon: Home },
        { id: 'help', label: '教程中心', icon: HelpCircle },
      ],
    },
  ];

  const [collapsed, setCollapsed] = useState<boolean>(() => {
    try { return window.localStorage.getItem('pix:sidebar-collapsed') === '1'; } catch { return false; }
  });
  const toggleCollapsed = () => {
    const next = !collapsed;
    setCollapsed(next);
    try { window.localStorage.setItem('pix:sidebar-collapsed', next ? '1' : '0'); } catch { /* ignore */ }
  };

  if (collapsed) {
    return (
      <aside className="relative z-10 flex h-screen w-[62px] shrink-0 flex-col border-r border-[#cfba95] bg-gradient-to-b from-[#ecdfcb] via-[#e5d6bd] to-[#deceb0] shadow-[10px_0_30px_-14px_rgba(88,64,36,0.45)]">
        <div className="flex h-14 shrink-0 items-center justify-center border-b border-[#e8dcc8]">
          <button type="button" onClick={toggleCollapsed} title="展开导航栏" className="flex h-8 w-8 items-center justify-center rounded-lg bg-white/70 text-[#8a6b3f] shadow-sm transition hover:bg-white hover:text-[#c48a00]">
            <ChevronsRight size={17} />
          </button>
        </div>
        <div className="custom-scrollbar min-h-0 flex-1 space-y-1 overflow-y-auto px-2 py-2">
          {navGroups.map((group) => group.items.filter((item) => item.visible !== false).map((item) => {
            const isDisabled = Boolean(item.disabled || (group.disabledReason && !item.bypassGroupDisabled));
            const isActive = activeTab === item.id;
            const Icon = item.icon;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => !isDisabled && onTabChange(item.id)}
                disabled={isDisabled}
                title={isDisabled ? (item.disabledReason || '暂未开放，敬请期待') : item.label}
                className={`flex h-9 w-full items-center justify-center rounded-lg transition ${
                  isDisabled
                    ? 'cursor-not-allowed opacity-40 grayscale'
                    : isActive
                      ? 'bg-gradient-to-r from-yellow-200 to-yellow-100 text-[#8a5a00] shadow-sm'
                      : 'text-[#8f7b66] hover:bg-white/70 hover:text-[#c48a00]'
                }`}
              >
                <Icon size={18} />
              </button>
            );
          }))}
        </div>
        <div className="shrink-0 space-y-1 border-t border-[#e8dcc8] p-2">
          <button
            type="button"
            onClick={() => void handleRestartEngine()}
            disabled={restartState === 'restarting'}
            title="重启 ComfyUI（危险操作）"
            className={`flex h-9 w-full items-center justify-center rounded-lg bg-white/70 transition hover:bg-white ${restartState === 'restarting' ? 'animate-pulse text-blue-500' : restartState === 'success' ? 'text-emerald-600' : restartState === 'error' ? 'text-red-600' : 'text-[#a8752e]'}`}
          >
            {restartState === 'success' ? <CheckCircle2 size={16} /> : restartState === 'error' ? <AlertCircle size={16} /> : <AlertTriangle size={16} />}
          </button>
          <button type="button" onClick={toggleCollapsed} title="展开导航栏" className="flex h-8 w-full items-center justify-center rounded-lg text-[#a8967c] transition hover:bg-white/70 hover:text-[#c48a00]">
            <ChevronsRight size={16} />
          </button>
        </div>
      </aside>
    );
  }

  return (
    <aside className="relative z-10 flex h-screen w-64 shrink-0 flex-col justify-between border-r border-[#cfba95] bg-gradient-to-b from-[#ecdfcb] via-[#e5d6bd] to-[#deceb0] shadow-[10px_0_30px_-14px_rgba(88,64,36,0.45)]">
      <div className="custom-scrollbar min-h-0 overflow-y-auto">
        <div className="border-b border-[#c8b28a]/50 bg-gradient-to-b from-white/25 to-transparent">
          <SidebarBrand />
        </div>
        <button type="button" onClick={toggleCollapsed} title="收起导航栏" className="absolute right-2 top-3 z-20 flex h-7 w-7 items-center justify-center rounded-lg bg-white/70 text-[#8a6b3f] shadow-sm transition hover:bg-white hover:text-[#c48a00]">
          <ChevronsLeft size={15} />
        </button>

        <nav className="space-y-5 px-4 pb-4">
          {navGroups.map((group) => (
            <div key={group.title}>
              <div className="mb-2 flex items-center justify-between gap-2 px-2">
                <span className="text-[11px] font-black tracking-[0.18em] text-[#8a6229]">{group.title}</span>
                {(group.badge || group.disabledReason) && (
                  <span className={`rounded-full border px-2 py-0.5 text-[9px] font-black tracking-wide ${group.disabledReason ? 'border-[#e0cfb2] bg-[#efe2cb] text-[#a17a45]' : 'border-violet-200 bg-violet-50 text-violet-700'}`}>{group.badge || group.disabledReason}</span>
                )}
              </div>
              <div className="space-y-1.5">
                {group.items.filter((item) => item.visible !== false).map((item) => {
                  const isDisabled = Boolean(item.disabled || (group.disabledReason && !item.bypassGroupDisabled));
                  const disabledReason = item.bypassGroupDisabled ? item.disabledReason : (group.disabledReason || item.disabledReason);
                  const isActive = activeTab === item.id;
                  const Icon = item.icon;
                  return (
                    <button
                      key={item.id}
                      onClick={() => !isDisabled && onTabChange(item.id)}
                      disabled={isDisabled}
                      title={isDisabled ? (disabledReason || '暂未开放，敬请期待') : item.label}
                      className={`group relative flex w-full items-center gap-3 rounded-xl border-l-4 px-4 py-3 font-extrabold transition-all duration-200 ${
                        isDisabled
                          ? 'cursor-not-allowed border-gray-200 bg-gray-100/70 text-gray-400 opacity-75 grayscale'
                          : isActive
                            ? 'border-yellow-500 bg-gradient-to-r from-yellow-200 via-yellow-100 to-white/30 text-[#8a5a00] shadow-sm'
                            : item.accent
                              ? 'border-amber-300 bg-gradient-to-r from-amber-100 via-orange-50 to-white text-[#8a5a00] shadow-sm hover:from-amber-200 hover:via-orange-100 hover:to-white'
                            : 'border-transparent text-[#5c5043] hover:bg-white/70 hover:text-[#332b23]'
                      }`}
                    >
                      <Icon size={19} className={isDisabled ? 'text-gray-400' : isActive ? 'text-[#c48a00]' : 'text-[#8f7b66] group-hover:text-[#c48a00]'} />
                      <span className="flex-1 whitespace-nowrap text-left text-[15px]">
                        <span className="block">{item.label}</span>
                        {isDisabled && item.disabledReason && <span className="mt-0.5 block text-[10px] font-bold text-gray-400">{item.disabledReason}</span>}
                      </span>
                      {item.badge && <span className="rounded-full bg-gray-200 px-2 py-0.5 text-[10px] font-black text-gray-500">{item.badge}</span>}
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
        </nav>
      </div>

      <div className="space-y-3 p-4">
        <DraftStoragePanel activeTab={activeTab} />
        <div className="rounded-xl border border-[#dbc9ab] bg-white/85 shadow-sm">
          <button
            type="button"
            onClick={() => setShowOptimizerSettings((value) => !value)}
            className="flex w-full items-start justify-between gap-2 rounded-xl px-3 py-2.5 text-left transition hover:bg-white"
          >
            <span className="flex min-w-0 items-center gap-2">
              <KeyRound size={15} className="shrink-0 text-[#c48a00]" />
              <span className="whitespace-normal break-words text-xs font-black leading-4 text-[#4b3d2f]">提示词优化设置（仅Pix会员可用）</span>
            </span>
            <Settings2 size={14} className="shrink-0 text-[#8f7b66]" />
          </button>
          {showOptimizerSettings && (
            <div className="border-t border-[#eadfce] p-3">
              <p className="mb-2 text-[11px] leading-5 text-[#8f7b66]">配置一次后，所有视频页面都可以手动点击“优化提示词”。图像工作区的 PIX API Key 请在图像工作区页面内填写。</p>
              <label className="mb-1 block text-[11px] font-bold text-[#6e6155]">PixAi API Key</label>
              <div className="relative">
                <input
                  type={showOptimizerKey ? 'text' : 'password'}
                  value={optimizerApiKey}
                  onChange={(event) => setOptimizerApiKey(event.target.value)}
                  placeholder={optimizerHasKey ? '已配置，输入新 Key 可替换' : '请输入 API Key'}
                  className="w-full rounded-lg border border-[#e4d8c4] bg-[#fffaf2] px-3 py-2 pr-9 text-xs outline-none focus:border-yellow-400 focus:ring-2 focus:ring-yellow-100"
                />
                <button type="button" onClick={() => setShowOptimizerKey((value) => !value)} className="absolute right-2 top-1/2 -translate-y-1/2 text-[#8f7b66]" title={showOptimizerKey ? '隐藏 Key' : '显示 Key'}>
                  {showOptimizerKey ? <EyeOff size={14} /> : <Eye size={14} />}
                </button>
              </div>
              <label className="mb-1 mt-2 block text-[11px] font-bold text-[#6e6155]">优化模型</label>
              <input value={optimizerModel} onChange={(event) => setOptimizerModel(event.target.value)} className="w-full rounded-lg border border-[#e4d8c4] bg-[#fffaf2] px-3 py-2 text-xs outline-none focus:border-yellow-400 focus:ring-2 focus:ring-yellow-100" />
              <label className="mb-1 mt-2 block text-[11px] font-bold text-[#6e6155]">输出语言</label>
              <select value={optimizerLanguage} onChange={(event) => setOptimizerLanguage(event.target.value)} className="w-full rounded-lg border border-[#e4d8c4] bg-white px-3 py-2 text-xs outline-none focus:border-yellow-400">
                <option value="中文">中文</option>
                <option value="English">English</option>
              </select>
              <div className="mt-3 flex gap-2">
                <button type="button" onClick={() => void saveOptimizerSettings()} disabled={optimizerSaving} className="flex flex-1 items-center justify-center gap-1 rounded-lg bg-yellow-400 px-2 py-2 text-[11px] font-black text-yellow-950 transition hover:bg-yellow-300 disabled:opacity-60">
                  <Save size={13} />{optimizerSaving ? '保存中...' : '保存设置'}
                </button>
                {optimizerHasKey && <button type="button" onClick={() => void clearOptimizerApiKey()} disabled={optimizerSaving} className="rounded-lg border border-red-200 bg-red-50 px-2 py-2 text-[11px] font-bold text-red-600 transition hover:bg-red-100 disabled:opacity-60">清除 Key</button>}
              </div>
              {optimizerMessage && <p className="mt-2 text-[11px] font-bold text-emerald-700">{optimizerMessage}</p>}
            </div>
          )}
        </div>

        <button
          onClick={handleRestartEngine}
          disabled={restartState === 'restarting'}
          className={`group relative flex w-full items-center justify-center gap-2 overflow-hidden rounded-xl border px-4 py-2 text-xs font-black shadow-sm transition-all ${
            restartState === 'restarting'
              ? 'cursor-not-allowed border-blue-200 bg-gradient-to-r from-blue-50 via-indigo-50 to-blue-50 text-blue-600'
              : restartState === 'success'
                ? 'border-emerald-300 bg-emerald-50 text-emerald-700 hover:bg-emerald-100'
                : restartState === 'error'
                  ? 'border-red-200 bg-red-50 text-red-600 hover:bg-red-100'
                  : 'border-amber-300 bg-gradient-to-r from-amber-50 to-orange-50 text-amber-800 shadow-amber-100 hover:border-orange-400 hover:from-amber-100 hover:to-orange-100 hover:text-orange-800'
          }`}
          title="危险操作：仅在爆显存或 ComfyUI 卡死时使用"
        >
          {restartState === 'restarting' && (
            <span className="absolute inset-0 animate-pulse bg-gradient-to-r from-transparent via-white/60 to-transparent" />
          )}
          {restartState === 'success' ? (
            <CheckCircle2 size={15} className="relative" />
          ) : restartState === 'error' ? (
            <AlertCircle size={15} className="relative" />
          ) : (
            <AlertTriangle size={15} className="relative" />
          )}
          <span className="relative">
            {restartState === 'restarting'
              ? '正在重启 ComfyUI...'
              : restartState === 'success'
                ? '重启成功'
                : restartState === 'error'
                  ? '重启失败'
                  : '重启Comfyui'}
          </span>
        </button>

        {showRestartWarning && (
          <div className="rounded-xl border border-amber-300 bg-gradient-to-br from-amber-50 to-orange-50 p-3 shadow-sm">
            <div className="flex items-start gap-2">
              <AlertTriangle size={17} className="mt-0.5 shrink-0 text-amber-600" />
              <div className="min-w-0">
                <p className="text-xs font-black text-amber-900">这是危险操作</p>
                <p className="mt-1 text-[11px] leading-relaxed text-amber-800">
                  仅在爆显存、ComfyUI 卡死或任务无法继续时使用。重启会中断当前生成任务，但不会重启云端实例。
                </p>
              </div>
            </div>
            <div className="mt-3 flex gap-2">
              <button
                type="button"
                onClick={() => setShowRestartWarning(false)}
                className="flex-1 rounded-lg border border-amber-200 bg-white/80 px-2 py-1.5 text-[11px] font-bold text-amber-800 transition hover:bg-white"
              >
                取消
              </button>
              <button
                type="button"
                onClick={() => void confirmRestartEngine()}
                className="flex-1 rounded-lg bg-amber-600 px-2 py-1.5 text-[11px] font-black text-white shadow-sm transition hover:bg-orange-600"
              >
                确认重启
              </button>
            </div>
          </div>
        )}

        {restartState === 'restarting' && (
          <div className="rounded-xl border border-blue-200 bg-blue-50/80 p-3 text-xs text-blue-700 shadow-inner">
            <div className="mb-2 flex items-center justify-between font-bold">
              <span className="flex items-center gap-1.5">
                <span className="h-1.5 w-1.5 animate-ping rounded-full bg-blue-500" />
                ComfyUI 正在恢复
              </span>
              <span>{restartProgress}%</span>
            </div>
            <div className="h-1.5 overflow-hidden rounded-full bg-blue-100">
              <div
                className="h-full rounded-full bg-gradient-to-r from-blue-400 via-indigo-500 to-cyan-400 transition-all duration-700"
                style={{ width: `${restartProgress}%` }}
              />
            </div>
            <p className="mt-2 leading-relaxed">{restartMessage}</p>
          </div>
        )}

        {restartState === 'success' && (
          <div className="flex items-start gap-2 rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-700 shadow-sm">
            <CheckCircle2 size={16} className="mt-0.5 shrink-0" />
            <div>
              <p className="font-black">重启成功</p>
              <p className="mt-0.5 leading-relaxed">{restartMessage}</p>
            </div>
          </div>
        )}

        {restartState === 'error' && (
          <div className="flex items-start gap-2 rounded-xl border border-red-200 bg-red-50 p-3 text-xs text-red-600 shadow-sm">
            <AlertCircle size={16} className="mt-0.5 shrink-0" />
            <div>
              <p className="font-black">重启失败</p>
              <p className="mt-0.5 leading-relaxed">{restartMessage}</p>
            </div>
          </div>
        )}

        <a
          href="https://www.xiangongyun.com/image/detail/de2afed6-3a25-4fcd-87f8-11f537a322d2"
          target="_blank"
          rel="noopener noreferrer"
          className="group flex items-center gap-3 rounded-xl border border-[#e4d8c4] bg-white/70 p-3 shadow-sm transition-all hover:border-yellow-300 hover:bg-white"
        >
          <div className="h-8 w-8 shrink-0 overflow-hidden rounded-lg border border-[#eadfce] bg-[#f8f3eb] p-0.5">
            <img src="/output.png" alt="Pix工作室" className="h-full w-full object-cover" />
          </div>
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-black text-[#4b3d2f] transition-colors group-hover:text-[#a36d00]">Pix工作室主页</p>
            <p className="text-[10px] text-[#8f7b66]">点击访问镜像详情</p>
          </div>
        </a>
      </div>
    </aside>
  );
};

export default Sidebar;


