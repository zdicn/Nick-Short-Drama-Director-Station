import { useEffect, useMemo, useRef, useState } from 'react';
import type { ChangeEvent, ReactElement } from 'react';
import { AlertCircle, Check, CheckCircle2, ChevronDown, ChevronLeft, ChevronRight, CopyPlus, ImagePlus, Loader2, Mic, Music, Plus, Play, SlidersHorizontal, Trash2, Video, VolumeX, Wand2, X } from 'lucide-react';
import PreviewToolbar from './PreviewToolbar';
import LocalH3OptimizerButton from './LocalH3OptimizerButton';
import SystemStatusBar from './SystemStatusBar';
import { RecommendedBadge, StepTitle } from './FormBits';
import { friendlyError, getApiBase } from './uiUtils';
import { restoreFileSlots, serializeFileSlots, usePersistentState } from './draftPersistence';
import { useSharedQueue } from './queueSync';
import { fileDropProps } from './fileDrop';
import { DIRECTOR_IMPORT_EVENT, mergeDirectorDraft, type DirectorDraftProject } from './directorDraftBus';
import { uploadDirectorProject } from './directorUpload';
import HelpButton from './HelpButton';

import {
  DIRECTOR_AUDIO_OPTIONS, getDirectorVoiceSelection, normalizeDirectorAudioMode,
  type DirectorAudioMode,
} from './directorAudioModes';

type MediaKind = 'image' | 'video' | 'audio';
type GenerateStatus = 'idle' | 'pending' | 'running' | 'completed' | 'error';
type AssetSlot = { assetId: string; file: File | null; previewUrl: string };
type MaterialGroup = { prompt: string; images: AssetSlot[]; videos: AssetSlot[]; audios: AssetSlot[] };
type Shot = {
  id: string;
  title: string;
  prompt: string;
  negativePrompt: string;
  durationSec: number;
  continuityFromPrev: boolean;
  runEnabled: boolean;
  images: AssetSlot[];
  videos: AssetSlot[];
  audios: AssetSlot[];
};
type DirectorProject = {
  frameRate: number;
  commonEnabled: boolean;
  common: MaterialGroup;
  shots: Shot[];
  runSelectEnabled: boolean;
  runSelection: number[];
  output: {
    aspectRatio: string;
    megapixels: number;
    width?: number;
    height?: number;
    refMaxSize?: number;
    audioMode: DirectorAudioMode;
    continuityEnabled: boolean;
    continuityOverlapFrames: number;
  };
  advanced: {
    cfg: number;
    seed: number;
    steps: number;
    sampler: string;
    scheduler: string;
    shiftVideo: number;
    shiftAudio: number;
    clearVramBetweenSegments: boolean;
    exportSourceImages: boolean;
  };
};

type UploadBundle = { assetId: string; file: File };

const ASPECT_RATIO_OPTIONS = [
  '1:1 (Square)',
  '2:3 (Portrait Photo)',
  '3:2 (Photo)',
  '3:4 (Portrait Standard)',
  '4:3 (Standard)',
  '9:16 (Portrait Widescreen)',
  '16:9 (Widescreen)',
  '21:9 (Ultrawide)',
];
const MEGAPIXEL_OPTIONS = [0.4, 0.6, 0.8, 1, 1.2, 1.5, 1.8, 2].map((value) => ({ value, label: `${value}MP` }));
const EXACT_16X9_OUTPUT: Record<string, { width: number; height: number }> = {
  '0.2': { width: 608, height: 352 },
  '0.3': { width: 736, height: 416 },
  '0.4': { width: 864, height: 480 },
  '0.5': { width: 960, height: 544 },
  '0.6': { width: 1056, height: 608 },
  '0.7': { width: 1152, height: 640 },
  '0.8': { width: 1216, height: 672 },
  '0.9': { width: 1280, height: 736 },
  '0.98': { width: 1344, height: 768 },
  '1': { width: 1376, height: 768 },
  '1.2': { width: 1504, height: 832 },
  '1.5': { width: 1664, height: 928 },
  '1.8': { width: 1824, height: 1024 },
  '2': { width: 1920, height: 1088 },
};
const createId = () => globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(16).slice(2)}`;
const createSlot = (assetId: string): AssetSlot => ({ assetId, file: null, previewUrl: '' });
const createMaterialGroup = (scope: string): MaterialGroup => ({
  prompt: '',
  images: Array.from({ length: 9 }, (_, index) => createSlot(`${scope}_image_${index + 1}`)),
  videos: Array.from({ length: 3 }, (_, index) => createSlot(`${scope}_video_${index + 1}`)),
  audios: Array.from({ length: 3 }, (_, index) => createSlot(`${scope}_audio_${index + 1}`)),
});
const createShot = (index: number): Shot => {
  const id = `shot_${createId()}`;
  return {
    id,
    title: `镜头 ${index + 1}`,
    prompt: '',
    negativePrompt: '',
    durationSec: 5,
    continuityFromPrev: index > 0,
    runEnabled: true,
    images: Array.from({ length: 9 }, (_, slot) => createSlot(`${id}_image_${slot + 1}`)),
    videos: Array.from({ length: 3 }, (_, slot) => createSlot(`${id}_video_${slot + 1}`)),
    audios: Array.from({ length: 3 }, (_, slot) => createSlot(`${id}_audio_${slot + 1}`)),
  };
};
const createProject = (): DirectorProject => ({
  frameRate: 24,
  commonEnabled: false,
  common: createMaterialGroup('common'),
  shots: [createShot(0)],
  runSelectEnabled: false,
  runSelection: [],
  output: {
    aspectRatio: '16:9 (Widescreen)',
    megapixels: 0.8,
    audioMode: 'generate',
    continuityEnabled: true,
    continuityOverlapFrames: 22,
  },
  advanced: {
    cfg: 1,
    seed: 0,
    steps: 8,
    sampler: 'res_multistep',
    scheduler: 'simple',
    shiftVideo: 12,
    shiftAudio: 3,
    clearVramBetweenSegments: true,
    exportSourceImages: false,
  },
});

const kindLabel = (kind: MediaKind) => (kind === 'image' ? '图像' : kind === 'video' ? '视频' : '音频');
const kindIcon = (kind: MediaKind, size = 18) => (kind === 'image' ? <ImagePlus size={size} /> : kind === 'video' ? <Video size={size} /> : <Music size={size} />);
const acceptByKind = (kind: MediaKind) => (kind === 'image' ? 'image/*' : kind === 'video' ? 'video/*' : 'audio/*');
const isMediaFile = (kind: MediaKind, file: File) => file.type.startsWith(`${kind}/`);
const formatDuration = (seconds: number) => {
  const total = Math.max(0, Math.round(seconds || 0));
  const min = Math.floor(total / 60);
  const sec = total % 60;
  return `${min > 0 ? `${min}:` : ''}${min > 0 ? String(sec).padStart(2, '0') : sec}s`;
};

const roundToMultiple = (value: number, multiple = 32) => Math.max(multiple, Math.round(value / multiple) * multiple);
const parseAspectRatio = (aspectRatio: string) => {
  const ratio = aspectRatio.split(' ')[0] || '16:9';
  const [w, h] = ratio.split(':').map(Number);
  return !w || !h ? { ratio: '16:9', w: 16, h: 9 } : { ratio, w, h };
};
const getAspectOutputSize = (aspectRatio: string, megapixels: number) => {
  const { ratio, w, h } = parseAspectRatio(aspectRatio);
  const exact = EXACT_16X9_OUTPUT[String(megapixels)];
  if (ratio === '16:9' && exact) return exact;
  if (ratio === '9:16' && exact) return { width: exact.height, height: exact.width };
  const targetArea = Math.max(0.1, megapixels) * 1_000_000;
  const rawWidth = Math.sqrt(targetArea * (w / h));
  const rawHeight = rawWidth * (h / w);
  return { width: roundToMultiple(rawWidth), height: roundToMultiple(rawHeight) };
};
const getAspectOutput = (aspectRatio: string, megapixels: number) => {
  const size = getAspectOutputSize(aspectRatio, megapixels);
  return `${size.width} x ${size.height}`;
};

const cloneSlots = (slots: AssetSlot[]) => slots.map((slot) => ({ ...slot }));
const cloneGroup = (group: MaterialGroup): MaterialGroup => ({ prompt: group.prompt, images: cloneSlots(group.images), videos: cloneSlots(group.videos), audios: cloneSlots(group.audios) });
const cloneShot = (shot: Shot): Shot => ({ ...shot, images: cloneSlots(shot.images), videos: cloneSlots(shot.videos), audios: cloneSlots(shot.audios) });
const serializeGroup = (group: MaterialGroup) => ({
  ...group,
  images: serializeFileSlots(group.images),
  videos: serializeFileSlots(group.videos),
  audios: serializeFileSlots(group.audios),
});
const serializeDirectorProject = (project: DirectorProject) => ({
  ...project,
  common: serializeGroup(project.common),
  shots: project.shots.map((shot) => ({
    ...shot,
    images: serializeFileSlots(shot.images),
    videos: serializeFileSlots(shot.videos),
    audios: serializeFileSlots(shot.audios),
  })),
});
const restoreGroup = (group: MaterialGroup): MaterialGroup => ({
  ...group,
  images: restoreFileSlots(group.images),
  videos: restoreFileSlots(group.videos),
  audios: restoreFileSlots(group.audios),
});
const restoreProject = (value: unknown): DirectorProject => {
  const project = value as DirectorProject;
  return {
    ...project,
    output: { ...project.output, audioMode: normalizeDirectorAudioMode(project.output.audioMode) },
    common: restoreGroup(project.common),
    shots: project.shots.map((shot) => ({
      ...shot,
      images: restoreFileSlots(shot.images),
      videos: restoreFileSlots(shot.videos),
      audios: restoreFileSlots(shot.audios),
    })),
  };
};

const DirectorPage = () => {
  const [project, setProject] = usePersistentState<DirectorProject>('director:project', createProject, { serialize: serializeDirectorProject, deserialize: restoreProject });
  const [selectedShotIndex, setSelectedShotIndex] = usePersistentState('director:selected-shot-index', 0);
  const [status, setStatus] = useState<GenerateStatus>('idle');
  const [statusText, setStatusText] = useState('等待你整理导演台项目');
  const [progress, setProgress] = useState(0);
  const [videoUrl, setVideoUrl] = useState('');
  const [promptOptimizerBusy, setPromptOptimizerBusy] = useState(false);
  const [uploadPhase, setUploadPhase] = useState<'upload' | 'commit' | null>(null);
  const uploadControllerRef = useRef<AbortController | null>(null);
  const commonPromptRef = useRef<HTMLTextAreaElement | null>(null);
  const shotPromptRef = useRef<HTMLTextAreaElement | null>(null);
  const [showCommonMaterialPicker, setShowCommonMaterialPicker] = useState(false);
  const [showShotMaterialPicker, setShowShotMaterialPicker] = useState(false);
  const [showAdvancedParams, setShowAdvancedParams] = useState(false); // 高级采样参数默认折叠
  const [openUploadGroups, setOpenUploadGroups] = useState<Record<string, boolean>>({}); // 视频/音频上传区默认折叠
  const isUploadGroupOpen = (scope: 'common' | 'shot', kind: MediaKind) => Boolean(openUploadGroups[`${scope}-${kind}`]);
  const toggleUploadGroup = (scope: 'common' | 'shot', kind: MediaKind) => setOpenUploadGroups((current) => ({ ...current, [`${scope}-${kind}`]: !current[`${scope}-${kind}`] }));

  const isGenerating = status === 'pending' || status === 'running';
  const isBusy = isGenerating || promptOptimizerBusy;
  const selectedShot = project.shots[selectedShotIndex] || project.shots[0];
  const selectedVoice = project.output.audioMode === 'reference' && selectedShot
    ? getDirectorVoiceSelection(project, selectedShot) : null;
  const totalDuration = useMemo(() => project.shots.reduce((sum, shot) => sum + Math.max(1, shot.durationSec || 0), 0), [project.shots]);
  const totalRunCount = useMemo(() => (project.runSelectEnabled ? project.shots.filter((shot) => shot.runEnabled).length : project.shots.length), [project]);
  const uploadedCommonCount = useMemo(() => [
    ...project.common.images,
    ...project.common.videos,
    ...project.common.audios,
  ].filter((slot) => slot.file).length, [project.common]);
  const uploadedShotCount = useMemo(() => [
    ...(selectedShot?.images || []),
    ...(selectedShot?.videos || []),
    ...(selectedShot?.audios || []),
  ].filter((slot) => slot.file).length, [selectedShot]);
  useEffect(() => {
    if (!project.shots[selectedShotIndex]) setSelectedShotIndex(Math.max(0, project.shots.length - 1));
  }, [project.shots, selectedShotIndex]);

  useEffect(() => {
    const handleDirectorImport = (event: Event) => {
      const detail = (event as CustomEvent<DirectorDraftProject>).detail;
      if (!detail || !Array.isArray(detail.shots) || detail.shots.length === 0) return;
      setProject((current) => mergeDirectorDraft(current, detail));
      if (detail.importMode === 'merge-shots') {
        setStatusText('当前镜头已回填；已回填镜头的编辑和预览保持不变');
        return;
      }
      setSelectedShotIndex(0);
      setVideoUrl('');
      setStatus('idle');
      setProgress(0);
      setStatusText('分镜已回填到导演台，可检查后开始生成');
    };
    window.addEventListener(DIRECTOR_IMPORT_EVENT, handleDirectorImport);
    return () => window.removeEventListener(DIRECTOR_IMPORT_EVENT, handleDirectorImport);
  }, []);

  const updateProject = (updater: (current: DirectorProject) => DirectorProject) => setProject((current) => updater(current));

  const updateShot = (shotIndex: number, updater: (shot: Shot) => Shot) => {
    updateProject((current) => ({
      ...current,
      shots: current.shots.map((shot, index) => (index === shotIndex ? updater(cloneShot(shot)) : shot)),
    }));
  };

  const updateGroupSlot = (group: MaterialGroup, slotIndex: number, kind: MediaKind, file: File | null): MaterialGroup => {
    const next = cloneGroup(group);
    const setter = kind === 'image' ? next.images : kind === 'video' ? next.videos : next.audios;
    const slot = setter[slotIndex];
    if (!slot) return group;
    if (slot.previewUrl) URL.revokeObjectURL(slot.previewUrl);
    setter[slotIndex] = file ? { ...slot, file, previewUrl: URL.createObjectURL(file) } : { ...slot, file: null, previewUrl: '' };
    return next;
  };

  const updateShotSlot = (shot: Shot, slotIndex: number, kind: MediaKind, file: File | null): Shot => {
    const next = cloneShot(shot);
    const setter = kind === 'image' ? next.images : kind === 'video' ? next.videos : next.audios;
    const slot = setter[slotIndex];
    if (!slot) return shot;
    if (slot.previewUrl) URL.revokeObjectURL(slot.previewUrl);
    setter[slotIndex] = file ? { ...slot, file, previewUrl: URL.createObjectURL(file) } : { ...slot, file: null, previewUrl: '' };
    return next;
  };

  const getPromptScope = (scope: 'common' | 'shot') => (scope === 'common' ? project.common.prompt : selectedShot?.prompt || '');
  const setPromptScope = (scope: 'common' | 'shot', next: string) => {
    if (scope === 'common') {
      updateProject((current) => ({ ...current, common: { ...cloneGroup(current.common), prompt: next } }));
      return;
    }
    updateShot(selectedShotIndex, (shot) => ({ ...shot, prompt: next }));
  };

  const insertPromptToken = (scope: 'common' | 'shot', token: string) => {
    const ref = scope === 'common' ? commonPromptRef : shotPromptRef;
    const value = getPromptScope(scope);
    const textarea = ref.current;
    if (!textarea) {
      setPromptScope(scope, `${value}${value ? ' ' : ''}${token} `);
      return;
    }
    const start = textarea.selectionStart ?? value.length;
    const end = textarea.selectionEnd ?? value.length;
    const next = `${value.slice(0, start)}${token} ${value.slice(end)}`;
    setPromptScope(scope, next);
    window.requestAnimationFrame(() => {
      textarea.focus();
      const pos = start + token.length + 1;
      textarea.setSelectionRange(pos, pos);
    });
  };

  const handlePromptChange = (scope: 'common' | 'shot', event: ChangeEvent<HTMLTextAreaElement>) => {
    const value = event.target.value;
    const cursor = event.target.selectionStart ?? value.length;
    setPromptScope(scope, value);
    const show = value[cursor - 1] === '@';
    if (scope === 'common') setShowCommonMaterialPicker(show);
    else setShowShotMaterialPicker(show);
  };

  const handlePromptFocus = (scope: 'common' | 'shot') => {
    if (scope === 'common') setShowCommonMaterialPicker(false);
    else setShowShotMaterialPicker(false);
  };

  const renderMaterialPicker = (scope: 'common' | 'shot', promptText: string, slots: Array<{ kind: MediaKind; label: string; token: string; file: File | null; previewUrl: string }>, visible: boolean) => {
    if (!visible) return null;
    const uploadedCount = slots.filter((item) => item.file).length;
    return (
      <div className="absolute left-0 right-0 top-full z-20 mt-2 rounded-2xl border border-yellow-200 bg-white p-3 shadow-[0_16px_45px_rgba(120,92,52,0.18)]">
        <div className="mb-2 flex items-center justify-between text-xs font-black text-[#4b3d2f]">
          <span>@素材选择菜单</span>
          <span className="text-[#8f7b66]">已上传 {uploadedCount} 个</span>
        </div>
        {slots.some((item) => item.file) ? (
          <div className="grid max-h-56 gap-2 overflow-y-auto sm:grid-cols-2">
            {slots.filter((item) => item.file).map((item) => (
              <button
                key={`${scope}-${item.token}`}
                type="button"
                onClick={() => insertPromptToken(scope, item.token)}
                title={item.file ? `${item.label}：${item.file.name}` : item.label}
                className="flex min-w-0 items-center gap-2 rounded-xl border border-yellow-200 bg-yellow-50 px-3 py-2 text-left shadow-sm transition hover:-translate-y-0.5 hover:border-yellow-400 hover:bg-yellow-100 hover:shadow-md"
              >
                {item.kind === 'image' && item.previewUrl ? <img src={item.previewUrl} alt={item.label} className="h-9 w-9 shrink-0 rounded-lg border border-white object-cover" /> : <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-white/80">{kindIcon(item.kind, 15)}</span>}
                <span className="min-w-0 flex-1">
                  <span className="block text-xs font-black text-[#704a00]">{item.label}</span>
                  <span className="block truncate text-[11px] text-[#8f7b66]">{item.file?.name || item.label}</span>
                </span>
                <span className="shrink-0 rounded-full bg-white/70 px-2 py-1 text-[10px] font-black text-[#704a00]">{item.token}</span>
              </button>
            ))}
          </div>
        ) : (
          <div className="rounded-xl bg-[#fffaf2] p-4 text-center text-xs text-[#8f7b66]">还没有上传素材。先上传素材后，再用 @ 绑定。</div>
        )}
        <div className="mt-2 text-[11px] text-[#8f7b66]">在提示词里输入 @，也可以点击下面的素材卡片快速插入。</div>
        <div className="mt-1 text-[11px] text-[#8f7b66]">当前长度：{promptText.trim().length}</div>
      </div>
    );
  };

  const handleUpload = (scope: 'common' | 'shot', kind: MediaKind, slotIndex: number, event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0] || null;
    handleUploadFile(scope, kind, slotIndex, file);
    event.target.value = '';
  };

  const handleUploadFile = (scope: 'common' | 'shot', kind: MediaKind, slotIndex: number, file: File | null) => {
    if (file && !isMediaFile(kind, file)) {
      alert(`请上传${kindLabel(kind)}文件`);
      return;
    }
    if (scope === 'common') {
      updateProject((current) => ({ ...current, common: updateGroupSlot(current.common, slotIndex, kind, file) }));
    } else if (selectedShot) {
      updateShot(selectedShotIndex, (shot) => updateShotSlot(shot, slotIndex, kind, file));
    }
  };

  const clearSlot = (scope: 'common' | 'shot', kind: MediaKind, slotIndex: number) => {
    if (scope === 'common') {
      updateProject((current) => ({ ...current, common: updateGroupSlot(current.common, slotIndex, kind, null) }));
      return;
    }
    if (selectedShot) {
      updateShot(selectedShotIndex, (shot) => updateShotSlot(shot, slotIndex, kind, null));
    }
  };

  // 只同步“镜头 N”这类默认标题；用户自定义的标题保持不动
  const withDefaultTitles = (shots: Shot[]) => shots.map((shot, index) => (
    /^镜头 \d+$/.test(shot.title) ? { ...shot, title: `镜头 ${index + 1}` } : shot
  ));

  const removeShot = (index: number) => {
    updateProject((current) => {
      const nextShots = current.shots.filter((_, shotIndex) => shotIndex !== index);
      return { ...current, shots: withDefaultTitles(nextShots.length ? nextShots : [createShot(0)]) };
    });
    setSelectedShotIndex((current) => Math.max(0, Math.min(current, project.shots.length - 2)));
  };

  const duplicateShot = (index: number) => {
    if (!project.shots[index]) return;
    const copy = cloneShot(project.shots[index]);
    copy.id = `shot_${createId()}`;
    copy.title = `${copy.title} 副本`;
    const copyMaterials = (slots: AssetSlot[], kind: MediaKind): AssetSlot[] => slots.map((slot, slotIndex) => ({
      ...slot,
      // File data is immutable; keep its bytes without allocating a second
      // large video. Bindings and preview URL lifetimes belong to this shot.
      assetId: `${copy.id}_${kind}_${slotIndex + 1}`,
      previewUrl: slot.file ? URL.createObjectURL(slot.file) : '',
    }));
    copy.images = copyMaterials(copy.images, 'image');
    copy.videos = copyMaterials(copy.videos, 'video');
    copy.audios = copyMaterials(copy.audios, 'audio');
    updateProject((current) => {
      const shots = [...current.shots];
      shots.splice(index + 1, 0, copy);
      return { ...current, shots };
    });
    setSelectedShotIndex(index + 1);
  };

  const serializeProject = (onlyIndices?: number[]) => ({
    ...project,
    output: {
      ...project.output,
      ...getAspectOutputSize(project.output.aspectRatio, project.output.megapixels),
      refMaxSize: Math.max(
        getAspectOutputSize(project.output.aspectRatio, project.output.megapixels).width,
        getAspectOutputSize(project.output.aspectRatio, project.output.megapixels).height,
      ),
      // 每个镜头单独导出 mp4（后端按此拼接成片，舞台可逐镜预览）
      exportMode: 'segments',
    },
    common: {
      prompt: project.common.prompt,
      images: project.common.images.flatMap((slot, index) => (slot.file ? [{ index, assetId: slot.assetId }] : [])),
      videos: project.common.videos.flatMap((slot, index) => (slot.file ? [{ index, assetId: slot.assetId }] : [])),
      audios: project.common.audios.flatMap((slot, index) => (slot.file ? [{ index, assetId: slot.assetId }] : [])),
    },
    shots: project.shots.map((shot, shotIndex) => ({
      id: shot.id,
      title: shot.title,
      prompt: shot.prompt,
      negativePrompt: shot.negativePrompt,
      durationSec: shot.durationSec,
      continuityFromPrev: shot.continuityFromPrev,
      runEnabled: shot.runEnabled,
      images: shot.images.flatMap((slot, index) => (slot.file ? [{ index, assetId: slot.assetId }] : [])),
      videos: shot.videos.flatMap((slot, index) => (slot.file ? [{ index, assetId: slot.assetId }] : [])),
      audios: shot.audios.flatMap((slot, index) => (slot.file ? [{ index, assetId: slot.assetId }] : [])),
      order: shotIndex,
    })),
    // onlyIndices 有值时：只提交这些镜头（用于「重新生成本镜」）
    runSelectEnabled: onlyIndices && onlyIndices.length ? true : project.runSelectEnabled,
    runSelection: onlyIndices && onlyIndices.length
      ? onlyIndices
      : (project.runSelectEnabled ? project.shots.flatMap((shot, index) => (shot.runEnabled ? [index] : [])) : []),
  });

  const collectUploadBundles = (): UploadBundle[] => {
    const bundles: UploadBundle[] = [];
    const pushSlots = (slots: AssetSlot[]) => {
      slots.forEach((slot) => { if (slot.file) bundles.push({ assetId: slot.assetId, file: slot.file }); });
    };
    pushSlots(project.common.images);
    pushSlots(project.common.videos);
    pushSlots(project.common.audios);
    project.shots.forEach((shot) => {
      pushSlots(shot.images);
      pushSlots(shot.videos);
      pushSlots(shot.audios);
    });
    return bundles;
  };

  const handleGenerate = async (onlyIndices?: number[]) => {
    if (uploadControllerRef.current || isBusy) return;
    const singleShot = Boolean(onlyIndices && onlyIndices.length);
    if (project.shots.length === 0) {
      alert('请至少保留一个镜头');
      return;
    }
    if (!project.shots.some((shot) => shot.prompt.trim() || project.common.prompt.trim())) {
      alert('请至少输入一个镜头提示词');
      return;
    }
    if (!singleShot && !totalRunCount) {
      alert('请至少选择一个参与运行的镜头');
      return;
    }
    if (project.output.audioMode === 'reference') {
      for (const [shotIndex, shot] of project.shots.entries()) {
        if (singleShot && !(onlyIndices || []).includes(shotIndex)) continue;
        if (!singleShot && project.runSelectEnabled && !shot.runEnabled) continue;
        const selection = getDirectorVoiceSelection(project, shot);
        if (selection.error) {
          alert(selection.error);
          return;
        }
      }
    }
    const controller = new AbortController();
    uploadControllerRef.current = controller;
    setUploadPhase('upload');
    setVideoUrl('');
    setStatus('pending');
    setProgress(3);
    setStatusText('正在加入导演台队列...');
    try {
      const projectPayload = serializeProject(onlyIndices);
      const bundles = collectUploadBundles();
      const taskId = await uploadDirectorProject({
        apiBase: getApiBase(), project: projectPayload, files: bundles, signal: controller.signal,
        onProgress: ({ percent, text, phase }) => {
          setProgress(percent);
          setStatusText(text);
          setUploadPhase(phase);
        },
      });
      setStatus('idle');
      setProgress(0);
      // 记住本项目提交的任务，只同步它的结果
      setCurrentTaskId(taskId);
      if (singleShot) {
        const shotNo = (onlyIndices || [])[0] + 1;
        appendLog(`已提交：任务 ${taskId.slice(0, 8)}，只重跑镜头 ${String(shotNo).padStart(2, '0')}`);
        setStatusText(`已只提交镜头 ${String(shotNo).padStart(2, '0')}，其他镜头保持不动`);
      } else {
        appendLog(`已提交：任务 ${taskId.slice(0, 8)}，共 ${totalRunCount} 个镜头`);
        setStatusText(`已加入总队列（任务 ${taskId.slice(0, 8)}），将分 ${Math.ceil(totalRunCount / 5)} 批生成，每批最多 5 个镜头`);
      }
    } catch (error) {
      setStatus('error');
      appendLog(friendlyError(error instanceof Error ? error.message : String(error)), 'error');
      setStatusText(controller.signal.aborted ? '已取消素材上传，再次生成可继续上传；尚未提交生成任务' : friendlyError(error instanceof Error ? error.message : error));
    } finally {
      uploadControllerRef.current = null;
      setUploadPhase(null);
    }
  };


  const renderSlot = (scope: 'common' | 'shot', kind: MediaKind, slot: AssetSlot, slotIndex: number) => (
    <div key={`${scope}-${kind}-${slot.assetId}`} className="rounded-xl border border-[#eadfce] bg-white p-2 shadow-sm">
      <div className="mb-2 flex items-center justify-between text-xs font-black text-[#4b3d2f]">
        <span>{kindLabel(kind)}{slotIndex + 1}</span>
        {slot.file && <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] text-emerald-700">已上传</span>}
      </div>
      {slot.previewUrl ? (
          <div {...(kind === 'image' ? fileDropProps((files) => { if (files[0]) handleUploadFile(scope, kind, slotIndex, files[0]); }, isBusy) : {})} className="relative overflow-hidden rounded-lg bg-[#1a1a1a]">
          {kind === 'image' && <img src={slot.previewUrl} alt={slot.assetId} className="h-28 w-full object-contain" />}
          {kind === 'video' && <video src={slot.previewUrl} controls className="h-28 w-full object-contain" />}
          {kind === 'audio' && <div className="flex h-24 flex-col items-center justify-center gap-2 px-2 text-xs text-[#c9bba8]"><Music size={22} /><audio src={slot.previewUrl} controls className="w-full" /></div>}
          <button type="button" onClick={() => clearSlot(scope, kind, slotIndex)} className="absolute right-1 top-1 rounded-full bg-black/60 p-1 text-white transition hover:bg-black/80"><X size={14} /></button>
        </div>
      ) : (
        <label {...(kind === 'image' ? fileDropProps((files) => { if (files[0]) handleUploadFile(scope, kind, slotIndex, files[0]); }, isBusy) : {})} className="flex h-28 cursor-pointer flex-col items-center justify-center gap-2 rounded-lg bg-[#fffaf2] text-center text-xs text-[#8f7b66] transition hover:bg-yellow-50">
          <span className="text-[#c48a00]">{kindIcon(kind, 24)}</span>
          <span className="font-bold text-[#4b3d2f]">拖入或点击上传</span>
          <input type="file" accept={acceptByKind(kind)} onChange={(event) => handleUpload(scope, kind, slotIndex, event)} disabled={isBusy} className="hidden" />
        </label>
      )}
      <div className="mt-2 truncate rounded-lg bg-[#fffaf2] px-2 py-1.5 text-[11px] text-[#7a6856]">{slot.file ? `${slot.file.name}（${(slot.file.size / 1024 / 1024).toFixed(1)}MB）` : '未上传'}</div>
    </div>
  );

  const renderSlotGrid = (scope: 'common' | 'shot', slots: AssetSlot[], kind: MediaKind) => (
    <div className="grid grid-cols-2 gap-2 lg:grid-cols-3">
      {slots.map((slot, index) => renderSlot(scope, kind, slot, index))}
    </div>
  );

  // 视频 / 音频上传区默认折叠，仅保留标题行与已上传数量
  const renderUploadGroup = (scope: 'common' | 'shot', kind: MediaKind, title: string) => {
    const slots = scope === 'common'
      ? (kind === 'video' ? project.common.videos : project.common.audios)
      : (kind === 'video' ? selectedShot?.videos : selectedShot?.audios);
    if (!slots) return null;
    const open = isUploadGroupOpen(scope, kind);
    const uploaded = slots.filter((slot) => slot.file).length;
    return (
      <div>
        <button type="button" onClick={() => toggleUploadGroup(scope, kind)} aria-expanded={open} className="flex w-full items-center justify-between gap-2 rounded-lg px-1 py-1.5 text-left transition hover:bg-[#fff3df]">
          <span className="flex min-w-0 flex-wrap items-center gap-2 text-xs font-black text-[#4b3d2f]">{title}
            <span className="text-[10px] font-bold text-[#8f7b66]">{slots.length} 个槽位{uploaded ? ` · 已上传 ${uploaded}` : ''}</span>
          </span>
          <span className="flex shrink-0 items-center gap-1 text-[11px] font-bold text-[#8f7b66]">{open ? '收起' : '展开'}<ChevronDown size={13} className={`transition-transform ${open ? 'rotate-180' : ''}`} /></span>
        </button>
        {open && <div className="mt-2">{renderSlotGrid(scope, slots, kind)}</div>}
      </div>
    );
  };

  const renderPromptTokenBar = (scope: 'common' | 'shot', promptText: string, slots: Array<{ label: string; token: string; file: File | null; icon: ReactElement }>) => (
    <div className="mt-2 flex flex-wrap gap-2">
      {slots.filter((item) => item.file).map((item) => (
        <button key={item.token} type="button" onClick={() => insertPromptToken(scope, item.token)} className="inline-flex items-center gap-1 rounded-full border border-yellow-200 bg-yellow-50 px-3 py-1.5 text-xs font-bold text-[#704a00] transition hover:bg-yellow-100">
          {item.icon}
          {item.label}
        </button>
      ))}
      {!slots.some((item) => item.file) && <span className="text-[11px] text-[#8f7b66]">先上传素材，再点击插入标签。</span>}
      <span className="ml-auto text-[11px] text-[#8f7b66]">提示词长度：{promptText.trim().length}</span>
    </div>
  );

  const commonTokenSlots = [
    ...project.common.images.map((slot, index) => ({ kind: 'image' as const, label: `图像${index + 1}`, token: `@图像${index + 1}`, file: slot.file, previewUrl: slot.previewUrl, icon: <ImagePlus size={12} /> })),
    ...project.common.videos.map((slot, index) => ({ kind: 'video' as const, label: `视频${index + 1}`, token: `@视频${index + 1}`, file: slot.file, previewUrl: slot.previewUrl, icon: <Video size={12} /> })),
    ...project.common.audios.map((slot, index) => ({ kind: 'audio' as const, label: `音频${index + 1}`, token: `@音频${index + 1}`, file: slot.file, previewUrl: slot.previewUrl, icon: <Music size={12} /> })),
  ];
  const shotTokenSlots = selectedShot ? [
    ...selectedShot.images.map((slot, index) => ({ kind: 'image' as const, label: `图像${index + 1}`, token: `@图像${index + 1}`, file: slot.file, previewUrl: slot.previewUrl, icon: <ImagePlus size={12} /> })),
    ...selectedShot.videos.map((slot, index) => ({ kind: 'video' as const, label: `视频${index + 1}`, token: `@视频${index + 1}`, file: slot.file, previewUrl: slot.previewUrl, icon: <Video size={12} /> })),
    ...selectedShot.audios.map((slot, index) => ({ kind: 'audio' as const, label: `音频${index + 1}`, token: `@音频${index + 1}`, file: slot.file, previewUrl: slot.previewUrl, icon: <Music size={12} /> })),
  ] : [];

  // ---------- 新布局：舞台/轨道所需的展示状态（不改变原有生成逻辑） ----------
  const [leftTab, setLeftTab] = useState<'prompt' | 'media'>('prompt');
  // 只认「本项目提交的那个任务」：避免把队列里别人的/历史的导演台任务贴到当前镜头
  const [currentTaskId, setCurrentTaskId] = usePersistentState('director:current-task', '');

  // 生成中的镜头：后端会把“当前正在生成的镜头号”写进 director_batch.current_shot
  const sharedQueue = useSharedQueue();
  const directorQueueTasks = useMemo(
    () => sharedQueue.data.filter((task) => task.type === 'director_r2v'),
    [sharedQueue.data],
  );
  const trackedDirectorTask = useMemo(
    () => (currentTaskId ? directorQueueTasks.find((task) => task.task_id === currentTaskId) || null : null),
    [directorQueueTasks, currentTaskId],
  );
  const activeDirectorTask = trackedDirectorTask
    && (trackedDirectorTask.status === 'queued' || trackedDirectorTask.status === 'submitting' || trackedDirectorTask.status === 'running')
    ? trackedDirectorTask
    : null;
  const resultDirectorTask = trackedDirectorTask;

  // 兜底：如果当前没记住任务（例如旧版本提交的、页面刷新后），只在「恰好有一个正在跑的任务」时认领它，
  // 绝不会去认领历史已完成的任务——那正是把别的任务结果贴到本项目的根源。
  useEffect(() => {
    if (currentTaskId) return;
    const running = directorQueueTasks.filter(
      (task) => task.status === 'queued' || task.status === 'submitting' || task.status === 'running',
    );
    if (running.length === 1) setCurrentTaskId(running[0].task_id);
  }, [currentTaskId, directorQueueTasks, setCurrentTaskId]);
  const generatingShotNo = activeDirectorTask?.director_batch?.current_shot || 0;
  const completedShotNos = useMemo(() => {
    const numbers = new Set<number>();
    (resultDirectorTask?.director_batch?.results || []).forEach((result) => result.shots.forEach((no) => numbers.add(no)));
    return numbers;
  }, [resultDirectorTask]);
  const [stageMode, setStageMode] = useState<'shot' | 'film'>('shot');
  const [shotVideos, setShotVideos] = useState<Record<string, string>>({});
  const [dragIndex, setDragIndex] = useState<number | null>(null);
  const [dragOverIndex, setDragOverIndex] = useState<number | null>(null);

  // ---------- 镜头多选 / 批量操作 ----------
  const [selectedShotIds, setSelectedShotIds] = useState<string[]>([]);
  const [batchBusy, setBatchBusy] = useState(false);
  const [batchText, setBatchText] = useState('');

  // ---------- 实时日志 ----------
  const [logs, setLogs] = useState<Array<{ id: number; time: string; text: string; level: 'info' | 'warn' | 'error' }>>([]);
  const logSeqRef = useRef(0);
  const logBoxRef = useRef<HTMLDivElement | null>(null);
  const appendLog = (text: string, level: 'info' | 'warn' | 'error' = 'info') => {
    const label = String(text || '').trim();
    if (!label) return;
    const time = new Date().toLocaleTimeString('zh-CN', { hour12: false });
    logSeqRef.current += 1;
    const entry = { id: logSeqRef.current, time, text: label, level };
    setLogs((current) => {
      const next = [...current, entry];
      return next.length > 120 ? next.slice(next.length - 120) : next;
    });
  };
  useEffect(() => {
    const box = logBoxRef.current;
    if (box) box.scrollTop = box.scrollHeight;
  }, [logs]);

  const isShotSelected = (id: string) => selectedShotIds.includes(id);
  const toggleShotSelected = (id: string) => setSelectedShotIds((current) => (
    current.includes(id) ? current.filter((item) => item !== id) : [...current, id]
  ));
  const allShotsSelected = project.shots.length > 0 && selectedShotIds.length === project.shots.length;
  const toggleSelectAllShots = () => setSelectedShotIds(allShotsSelected ? [] : project.shots.map((shot) => shot.id));

  const updateShotById = (id: string, updater: (shot: Shot) => Shot) => {
    updateProject((current) => ({
      ...current,
      shots: current.shots.map((shot) => (shot.id === id ? updater(cloneShot(shot)) : shot)),
    }));
  };

  // 单个镜头的本地提示词优化：与 LocalH3OptimizerButton 使用同一个后端接口
  const runLocalOptimizer = async (shot: Shot): Promise<{ text: string; englishFallback: boolean }> => {
    const form = new FormData();
    form.append('page', 'director');
    form.append('prompt', shot.prompt);
    form.append('duration', String(shot.durationSec));
    form.append('aspect_ratio', 'original');
    form.append('longest_side', '1024');
    shot.images.forEach((slot, index) => { if (slot.file) form.append(`image_${index + 1}`, slot.file); });
    form.append('uploaded_slots', JSON.stringify({
      videos: shot.videos.flatMap((slot, index) => (slot.file ? [String(index + 1)] : [])),
      audios: shot.audios.flatMap((slot, index) => (slot.file ? [String(index + 1)] : [])),
    }));

    const response = await fetch(`${getApiBase()}/queue/local_h3_optimizer`, { method: 'POST', body: form });
    const data = await response.json();
    if (!response.ok || !data.task_id) throw new Error(data.detail || '提交优化任务失败');
    const taskId: string = data.task_id;

    const deadline = Date.now() + 10 * 60 * 1000;
    while (Date.now() < deadline) {
      await new Promise((resolve) => window.setTimeout(resolve, 2500));
      const result = await fetch(`${getApiBase()}/queue/tasks/${encodeURIComponent(taskId)}`);
      if (!result.ok) {
        if (result.status === 404) throw new Error('优化任务已被清除或后端已重启');
        continue;
      }
      const payload = await result.json();
      const task = payload.task;
      if (!task) continue;
      if (task.status === 'completed') {
        if (!task.optimized_prompt?.trim()) throw new Error('优化结果为空');
        return { text: task.optimized_prompt as string, englishFallback: Boolean(task.english_fallback) };
      }
      if (task.status === 'failed' || task.status === 'cancelled') {
        throw new Error(task.error || task.stage || '优化失败');
      }
    }
    throw new Error('优化超时');
  };

  const optimizeSelectedShots = async () => {
    const targets = project.shots.filter((shot) => selectedShotIds.includes(shot.id));
    if (!targets.length || batchBusy) return;
    setBatchBusy(true);
    setPromptOptimizerBusy(true);
    setBatchText(`准备优化 ${targets.length} 个镜头…`);
    let ok = 0;
    let failed = 0;
    let english = 0;
    try {
      for (let index = 0; index < targets.length; index += 1) {
        const shot = targets[index];
        if (!shot.prompt.trim()) {
          failed += 1;
          setBatchText(`「${shot.title || '未命名'}」没有提示词，已跳过`);
          continue;
        }
        setBatchText(`正在优化 ${index + 1}/${targets.length}：${shot.title || '未命名镜头'}`);
        try {
          const result = await runLocalOptimizer(shot);
          updateShotById(shot.id, (current) => ({ ...current, prompt: result.text }));
          if (result.englishFallback) english += 1;
          ok += 1;
        } catch (error) {
          failed += 1;
          setBatchText(`「${shot.title || '未命名'}」优化失败：${friendlyError(error instanceof Error ? error.message : '未知错误')}`);
        }
      }
      const tail = english ? `（其中 ${english} 个返回英文结果，中文输出补丁未生效）` : '';
      setBatchText(failed
        ? `批量优化结束：成功 ${ok} 个，失败 ${failed} 个${tail}`
        : `批量优化完成：${ok} 个镜头已更新提示词${tail}`);
    } finally {
      setBatchBusy(false);
      setPromptOptimizerBusy(false);
    }
  };

  const deleteSelectedShots = () => {
    const targets = project.shots.filter((shot) => selectedShotIds.includes(shot.id));
    if (!targets.length || batchBusy) return;
    if (!window.confirm(`确定删除选中的 ${targets.length} 个镜头？删除后无法撤销。`)) return;
    updateProject((current) => {
      const rest = current.shots.filter((shot) => !selectedShotIds.includes(shot.id));
      return { ...current, shots: withDefaultTitles(rest.length ? rest : [createShot(0)]) };
    });
    setSelectedShotIds([]);
    setBatchText(`已删除 ${targets.length} 个镜头`);
  };

  const runShotList = project.runSelectEnabled ? project.shots.filter((shot) => shot.runEnabled) : project.shots;
  const batchOfShot = (shot: Shot) => {
    const position = runShotList.findIndex((item) => item.id === shot.id);
    return position < 0 ? 1 : Math.floor(position / 5) + 1;
  };
  const selectedBatch = selectedShot ? batchOfShot(selectedShot) : 1;
  const stageVideo = stageMode === 'film' ? videoUrl : (selectedShot ? shotVideos[selectedShot.id] || '' : '');
  const resolveMediaUrl = (url: string) => (url.startsWith('http') ? url : `${getApiBase()}${url}`);

  // 队列面板已移除，这里保留唯一的“取消”入口，避免任务卡住时无法停止
  const cancelActiveDirectorTask = async () => {
    const taskId = activeDirectorTask?.task_id;
    if (!taskId) return;
    try {
      await fetch(`${getApiBase()}/queue/tasks/${taskId}/cancel`, { method: 'POST' });
      setStatusText('已请求取消，正在停止当前批次…');
      appendLog('已请求取消当前任务', 'warn');
    } catch (error) {
      setStatusText(friendlyError(error instanceof Error ? error.message : '取消失败'));
    }
  };

  // 队列面板已移除；这里把后端回报的「每个镜头自己的视频」同步到轨道缩略图和舞台。
  // 视频按镜头 id 保存：删除/拖动镜头后不会串到别的镜头上。
  const syncedTaskRef = useRef('');
  const videoTaskRef = useRef('');
  const slotOwnerRef = useRef<Record<string, string>>({});
  const dismissedVideoRef = useRef<string[]>([]);
  // 记录每个镜头的片段来自哪个任务：用于「旧片段 + 新重跑片段」合成成片
  const shotSegmentsRef = useRef<Record<string, { taskId: string; shotNo: number }>>({});
  const lastRunSingleRef = useRef(false);

  const mergeFilm = async (auto = false) => {
    const segments = project.shots
      .map((shot) => shotSegmentsRef.current[shot.id])
      .filter((item): item is { taskId: string; shotNo: number } => Boolean(item))
      .map((item) => ({ task_id: item.taskId, shot_no: item.shotNo }));

    if (segments.length < 2) {
      if (!auto) setStatusText('至少需要两个镜头的片段才能合成成片');
      return;
    }

    setStatusText(`正在合成成片（${segments.length} 个镜头）…`);
    try {
      const response = await fetch(`${getApiBase()}/director/merge_segments`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ segments }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data?.detail || '合成失败');
      setVideoUrl(resolveMediaUrl(data.url));
      setStageMode('film');
      const skipped = (data.skipped || []).length;
      setStatusText(`成片已合成：${data.merged} 个镜头${skipped ? `，${skipped} 个镜头缺片段已跳过` : ''}`);
      appendLog(`成片已合成：${data.merged} 个镜头${skipped ? `（跳过 ${skipped} 个）` : ''}`, 'info');
    } catch (error) {
      setStatusText(friendlyError(error instanceof Error ? error.message : '合成失败'));
    }
  };

  const clearStageVideo = () => {
    if (stageMode === 'film') {
      setVideoUrl('');
      return;
    }
    const shot = selectedShot;
    if (!shot) return;
    setShotVideos((current) => {
      if (!(shot.id in current)) return current;
      const next = { ...current };
      delete next[shot.id];
      return next;
    });
    if (!dismissedVideoRef.current.includes(shot.id)) {
      dismissedVideoRef.current = [...dismissedVideoRef.current, shot.id];
    }
    setStatusText('已清除该镜头的预览，重新生成前不会再出现');
  };

  useEffect(() => {
    const task = resultDirectorTask;
    const results = task?.director_batch?.results;
    if (!task || !results?.length) return;
    if (videoTaskRef.current !== task.task_id) {
      videoTaskRef.current = task.task_id;
      dismissedVideoRef.current = [];
    }
    // 首次见到某一段时记住它属于哪个镜头 id；后续即使增删镜头也不改绑
    const ownerOf = (slot: number) => {
      const key = `${task.task_id}:${slot}`;
      const known = slotOwnerRef.current[key];
      if (known) return known;
      const shot = project.shots[slot - 1];
      if (!shot) return '';
      slotOwnerRef.current[key] = shot.id;
      return shot.id;
    };
    setShotVideos((current) => {
      let changed = false;
      const next = { ...current };
      const bind = (slot: number, url: string) => {
        if (!url) return;
        const shotId = ownerOf(slot);
        if (!shotId || dismissedVideoRef.current.includes(shotId)) return;
        if (next[shotId] !== url) {
          next[shotId] = url;
          changed = true;
        }
        const match = url.match(/\/director\/segment\/([^/]+)\/(\d+)/);
        if (match) {
          shotSegmentsRef.current[shotId] = { taskId: match[1], shotNo: Number(match[2]) };
        }
      };
      results.forEach((item) => {
        const segments = item.segments || [];
        if (segments.length) {
          segments.forEach((segment) => bind(segment.shot, resolveMediaUrl(segment.url)));
          return;
        }
        // 旧任务没有分段文件：退回该批次的整段视频
        const url = resolveMediaUrl(item.video_url);
        (item.shots || []).forEach((slot) => bind(slot, url));
      });
      return changed ? next : current;
    });
    if (task.status === 'completed' && syncedTaskRef.current !== task.task_id) {
      syncedTaskRef.current = task.task_id;
      const mergedUrl = task.director_batch?.merged_url ? resolveMediaUrl(task.director_batch.merged_url) : '';
      const fallback = results[results.length - 1]?.video_url;
      setStatus('completed');
      setProgress(100);
      if (lastRunSingleRef.current) {
        // 只重跑了一个镜头：用「旧片段 + 新片段」重新合成完整成片
        void mergeFilm(true);
      } else {
        setVideoUrl(mergedUrl || (fallback ? resolveMediaUrl(fallback) : ''));
        setStatusText('导演台生成完成，已自动切换到结果预览');
      }
    }
  }, [resultDirectorTask, project.shots]);

  // 把任务状态/阶段/片段就绪写进实时日志
  const lastTaskLogRef = useRef('');
  const seenSegmentsRef = useRef(-1);
  useEffect(() => {
    const task = trackedDirectorTask;
    if (!task) return;
    const batch = task.director_batch;
    const segments = (batch?.results || []).flatMap((item) => item.segments || []);
    const key = `${task.status}|${task.stage || ''}`;
    if (key !== lastTaskLogRef.current) {
      lastTaskLogRef.current = key;
      const statusLabel = task.status === 'completed' ? '完成'
        : task.status === 'failed' ? '失败'
          : task.status === 'cancelled' ? '已取消' : '进行中';
      const level: 'info' | 'warn' | 'error' = task.status === 'failed' ? 'error'
        : task.status === 'cancelled' ? 'warn' : 'info';
      appendLog(`${statusLabel}｜${task.stage || ''}`, level);
    }
    if (segments.length !== seenSegmentsRef.current) {
      if (seenSegmentsRef.current >= 0 && segments.length > seenSegmentsRef.current) {
        segments.slice(seenSegmentsRef.current).forEach((segment) => appendLog(`镜头 ${segment.shot} 的片段已就绪，可先播放`));
      }
      seenSegmentsRef.current = segments.length;
    }
  }, [trackedDirectorTask]);

  const addShot = () => {
    updateProject((current) => ({ ...current, shots: [...current.shots, createShot(current.shots.length)] }));
    // 新增后把轨道滚到末尾，保证新镜头与“新增”按钮都可见
    window.setTimeout(() => {
      const el = stripRef.current;
      if (el) el.scrollTo({ left: el.scrollWidth, behavior: 'smooth' });
    }, 80);
  };

  // 镜头轨道横向滚动：滚轮、左右翻页按钮
  const stripRef = useRef<HTMLDivElement | null>(null);
  const [trackScroll, setTrackScroll] = useState({ left: false, right: false });
  const scrollTrack = (direction: number) => {
    const el = stripRef.current;
    if (!el) return;
    el.scrollBy({ left: direction * Math.max(180, el.clientWidth * 0.75), behavior: 'smooth' });
  };
  useEffect(() => {
    const el = stripRef.current;
    if (!el) return;
    const sync = () => setTrackScroll({
      left: el.scrollLeft > 4,
      right: el.scrollLeft + el.clientWidth < el.scrollWidth - 4,
    });
    const onWheel = (event: WheelEvent) => {
      if (Math.abs(event.deltaY) <= Math.abs(event.deltaX)) return;
      if (el.scrollWidth <= el.clientWidth) return;
      event.preventDefault();
      el.scrollLeft += event.deltaY;
    };
    sync();
    el.addEventListener('scroll', sync, { passive: true });
    el.addEventListener('wheel', onWheel, { passive: false });
    const observer = new ResizeObserver(sync);
    observer.observe(el);
    return () => {
      el.removeEventListener('scroll', sync);
      el.removeEventListener('wheel', onWheel);
      observer.disconnect();
    };
  }, [project.shots.length]);

  const startGenerate = (onlyIndices?: number[]) => {
    const singleShot = Boolean(onlyIndices && onlyIndices.length);
    lastRunSingleRef.current = singleShot;
    if (singleShot) {
      // 只重跑当前镜头：保留其他镜头已生成的片段
      const target = project.shots[(onlyIndices || [])[0]];
      setShotVideos((current) => {
        if (!target) return current;
        const next = { ...current };
        delete next[target.id];
        return next;
      });
      if (target) delete shotSegmentsRef.current[target.id];
      setStageMode('shot');
    } else {
      setShotVideos({});
      shotSegmentsRef.current = {};
    }
    slotOwnerRef.current = {};
    dismissedVideoRef.current = [];
    // 提交前先解绑，避免上传期间又把上一个任务的旧分段贴回来
    setCurrentTaskId('');
    setLogs([]);
    lastTaskLogRef.current = '';
    seenSegmentsRef.current = -1;
    appendLog('开始提交生成任务…');
    void handleGenerate(onlyIndices);
  };

  const moveShot = (from: number, to: number) => {
    if (from === to || from < 0 || to < 0 || from >= project.shots.length || to >= project.shots.length) return;
    updateProject((current) => {
      const next = [...current.shots];
      const [moved] = next.splice(from, 1);
      if (!moved) return current;
      next.splice(to, 0, moved);
      return { ...current, shots: withDefaultTitles(next) };
    });
    setSelectedShotIndex(to);
  };

  const currentAudioLabel = DIRECTOR_AUDIO_OPTIONS.find((option) => option.value === project.output.audioMode)?.label || '';

  return (
    <main className="flex h-full min-h-0 flex-col overflow-hidden bg-[#f8f3eb]">
      {/* ============ 顶栏 ============ */}
      <header className="flex h-12 shrink-0 items-center gap-3 border-b border-[#e6dbca] bg-[#faf6ee] px-3">
        <h1 className="flex shrink-0 items-center gap-2 text-sm font-black text-[#3f3125]">
          <Wand2 size={16} className="text-[#c48a00]" />
          MiniMax H3 导演台
          <HelpButton tab="director-r2v" />
        </h1>
        <span className="hidden shrink-0 items-center gap-1.5 text-[11px] font-bold text-[#a8977f] xl:flex">
          导演台<span className="text-[#d8c9b3]">/</span>镜头 {selectedShotIndex + 1}
          {selectedShot?.title && selectedShot.title !== `镜头 ${selectedShotIndex + 1}` && (
            <span className="max-w-[180px] truncate text-[#8b7a65]">{selectedShot.title}</span>
          )}
        </span>
        <div className="ml-auto min-w-0"><SystemStatusBar compact /></div>
      </header>

      {/* ============ 主体：左参数 / 舞台 / 右参数 ============ */}
      <section className="grid min-h-0 flex-1 gap-2.5 px-2.5 pt-2.5 grid-cols-[348px_minmax(0,1fr)_376px]">

        {/* ---- 左：镜头参数（只影响当前镜头） ---- */}
        <aside className="flex min-h-0 flex-col overflow-hidden rounded-xl border border-[#e6dbca] bg-white/85 shadow-sm">
          <div className="flex h-10 shrink-0 items-center gap-2 border-b border-[#f0e8db] px-3">
            <span className="text-xs font-black text-[#3f3125]">镜头参数</span>
            <span className="rounded bg-[#f3ece0] px-1.5 py-0.5 text-[10px] font-black text-[#a8906f]">{String(selectedShotIndex + 1).padStart(2, '0')}</span>
            <span className="ml-auto text-[10px] font-bold text-[#a8977f]">{project.shots.length} 个镜头</span>
          </div>

          <div className="custom-scrollbar min-h-0 flex-1 overflow-y-auto px-3 py-3">
            <div className="flex gap-0.5 rounded-lg bg-[#f3ece0] p-0.5">
              <button type="button" onClick={() => setLeftTab('prompt')} className={`flex-1 rounded-md py-1.5 text-[11px] font-black transition ${leftTab === 'prompt' ? 'bg-white text-[#2c2721] shadow-sm' : 'text-[#8b7a65] hover:text-[#5d4f3f]'}`}>提示词</button>
              <button type="button" onClick={() => setLeftTab('media')} className={`flex-1 rounded-md py-1.5 text-[11px] font-black transition ${leftTab === 'media' ? 'bg-white text-[#2c2721] shadow-sm' : 'text-[#8b7a65] hover:text-[#5d4f3f]'}`}>
                素材 <span className="text-[10px] font-bold text-[#a8977f]">{uploadedShotCount}</span>
              </button>
            </div>

            {leftTab === 'prompt' ? (
              selectedShot ? (
                <div className="mt-3 space-y-3">
                  <div className="grid grid-cols-[1fr_74px] gap-2">
                    <label className="block">
                      <span className="mb-1 block text-[11px] font-black text-[#7d6d59]">镜头标题</span>
                      <input value={selectedShot.title} onChange={(event) => updateShot(selectedShotIndex, (shot) => ({ ...shot, title: event.target.value }))} className="w-full rounded-lg border border-[#e4d8c4] bg-[#fffaf2] px-2.5 py-2 text-xs outline-none focus:border-yellow-400" />
                    </label>
                    <label className="block">
                      <span className="mb-1 block text-[11px] font-black text-[#7d6d59]">时长</span>
                      <input type="number" min={1} max={60} step={0.5} value={selectedShot.durationSec} onChange={(event) => updateShot(selectedShotIndex, (shot) => ({ ...shot, durationSec: Number(event.target.value || 0) }))} className="w-full rounded-lg border border-[#e4d8c4] bg-[#fffaf2] px-2.5 py-2 text-xs outline-none focus:border-yellow-400" />
                    </label>
                  </div>

                  <div>
                    <div className="mb-1 flex items-center justify-between">
                      <span className="text-[11px] font-black text-[#7d6d59]">镜头提示词</span>
                      <span className="text-[10px] font-bold text-[#a8977f]">{selectedShot.prompt.trim().length} 字</span>
                    </div>
                    <div className="relative">
                      <textarea
                        ref={shotPromptRef}
                        value={selectedShot.prompt}
                        onChange={(event) => handlePromptChange('shot', event)}
                        onKeyUp={(event) => {
                          const value = event.currentTarget.value;
                          const cursor = event.currentTarget.selectionStart ?? value.length;
                          setShowShotMaterialPicker(value[cursor - 1] === '@');
                        }}
                        onClick={(event) => {
                          const value = event.currentTarget.value;
                          const cursor = event.currentTarget.selectionStart ?? value.length;
                          setShowShotMaterialPicker(value[cursor - 1] === '@');
                        }}
                        onFocus={() => handlePromptFocus('shot')}
                        rows={6}
                        placeholder="写这个镜头里具体发生什么，尽量明确主体、动作、镜头、情绪、光线。输入 @ 可绑定素材。"
                        className="w-full resize-none rounded-lg border border-[#e4d8c4] bg-[#fffaf2] p-2.5 text-xs leading-5 outline-none focus:border-yellow-400"
                      />
                      {renderMaterialPicker(
                        'shot',
                        selectedShot.prompt,
                        shotTokenSlots.map((item) => ({ ...item, previewUrl: item.previewUrl || '' })),
                        showShotMaterialPicker,
                      )}
                    </div>
                    {renderPromptTokenBar('shot', selectedShot.prompt, shotTokenSlots)}
                    <LocalH3OptimizerButton
                      key={selectedShot.id}
                      page="director"
                      prompt={selectedShot.prompt}
                      onChange={(value) => updateShot(selectedShotIndex, (shot) => ({ ...shot, prompt: value }))}
                      duration={selectedShot.durationSec}
                      images={selectedShot.images.map((slot) => slot.file)}
                      videos={selectedShot.videos.map((slot) => slot.file)}
                      audios={selectedShot.audios.map((slot) => slot.file)}
                      disabled={isGenerating}
                      showHints={false}
                      onBusyChange={setPromptOptimizerBusy}
                    />
                  </div>

                  <label className="block">
                    <span className="mb-1 block text-[11px] font-black text-[#7d6d59]">负面提示词 <span className="font-bold text-[#b3a189]">可选</span></span>
                    <textarea
                      value={selectedShot.negativePrompt}
                      onChange={(event) => updateShot(selectedShotIndex, (shot) => ({ ...shot, negativePrompt: event.target.value }))}
                      rows={2}
                      placeholder="可选"
                      className="w-full resize-none rounded-lg border border-[#e4d8c4] bg-[#fffaf2] p-2.5 text-xs leading-5 outline-none focus:border-yellow-400"
                    />
                  </label>

                  <div className="space-y-2 rounded-lg bg-[#faf6ee] p-2.5">
                    <label className="flex items-center gap-2 text-[11px] font-bold text-[#6e6155]">
                      <input type="checkbox" checked={selectedShot.continuityFromPrev} onChange={(event) => updateShot(selectedShotIndex, (shot) => ({ ...shot, continuityFromPrev: event.target.checked }))} className="h-3.5 w-3.5" />
                      引用上一镜头
                    </label>
                    <p className="text-[10px] leading-4 text-[#a8977f]">连续剧情、同一人物、同一场景时勾选；完全不同场景或第一个镜头通常不勾选。</p>
                    <label className="flex items-center gap-2 border-t border-[#efe5d5] pt-2 text-[11px] font-bold text-[#6e6155]">
                      <input type="checkbox" checked={selectedShot.runEnabled} onChange={(event) => updateShot(selectedShotIndex, (shot) => ({ ...shot, runEnabled: event.target.checked }))} className="h-3.5 w-3.5" />
                      参与运行
                    </label>
                    <p className="text-[10px] leading-4 text-[#a8977f]">取消勾选后该镜头会被跳过，不生成、也不占用本次任务的处理时间。</p>
                  </div>
                </div>
              ) : null
            ) : (
              <div className="mt-3 space-y-3">
                <div>
                  <div className="mb-1.5 text-[11px] font-black text-[#7d6d59]">镜头图像</div>
                  {selectedShot && renderSlotGrid('shot', selectedShot.images, 'image')}
                </div>
                {renderUploadGroup('shot', 'video', '镜头视频')}
                {renderUploadGroup('shot', 'audio', '镜头音频')}
              </div>
            )}

            <div className="mt-3 rounded-lg bg-[#faf6ee] p-2.5">
              <div className="flex items-center justify-between text-[11px] font-black text-[#7d6d59]">
                <span>导演台概览</span>
                <span className="font-bold text-[#a8977f]">总时长 {formatDuration(totalDuration)}</span>
              </div>
              <div className="mt-1.5 grid grid-cols-2 gap-1.5 text-[10.5px] text-[#8b7a65]">
                <div>镜头数 <b className="text-[#2c2721]">{project.shots.length}</b></div>
                <div>运行 <b className="text-[#2c2721]">{totalRunCount}</b></div>
                <div>比例 <b className="text-[#2c2721]">{project.output.aspectRatio.split(' ')[0]}</b></div>
                <div>输出 <b className="text-[#2c2721]">{project.output.megapixels}MP</b></div>
              </div>
            </div>

            {/* 公共素材：保持原有隐藏状态，逻辑不变 */}
            <div className="hidden" aria-hidden="true">
              <StepTitle step={1} tip="公共素材可以被所有镜头复用；空着的槽位不会提交。">公共素材</StepTitle>
              <div className="mb-2 inline-flex rounded-full bg-yellow-100 px-2 py-0.5 text-[10px] font-black text-[#9c6500]">已上传 {uploadedCommonCount} 个</div>
              <label className="mb-3 flex items-center gap-2 rounded-xl bg-[#f8f3eb] px-3 py-2 text-sm font-bold text-[#6e6155]">
                <input type="checkbox" checked={project.commonEnabled} onChange={(event) => updateProject((current) => ({ ...current, commonEnabled: event.target.checked }))} />
                启用公共参数
              </label>
              <div className="relative">
                <textarea
                  ref={commonPromptRef}
                  value={project.common.prompt}
                  onChange={(event) => handlePromptChange('common', event)}
                  onKeyUp={(event) => {
                    const value = event.currentTarget.value;
                    const cursor = event.currentTarget.selectionStart ?? value.length;
                    setShowCommonMaterialPicker(value[cursor - 1] === '@');
                  }}
                  onClick={(event) => {
                    const value = event.currentTarget.value;
                    const cursor = event.currentTarget.selectionStart ?? value.length;
                    setShowCommonMaterialPicker(value[cursor - 1] === '@');
                  }}
                  onFocus={() => handlePromptFocus('common')}
                  rows={4}
                  placeholder="公共提示词：人物锁定、风格、整体气氛…… 输入 @ 可绑定素材。"
                  className="w-full resize-none rounded-xl border border-[#e4d8c4] bg-[#fffaf2] p-3 text-sm outline-none focus:border-yellow-400"
                />
                {renderMaterialPicker(
                  'common',
                  project.common.prompt,
                  commonTokenSlots.map((item) => ({ ...item, previewUrl: item.previewUrl || '' })),
                  showCommonMaterialPicker,
                )}
              </div>
              {renderPromptTokenBar('common', project.common.prompt, commonTokenSlots)}
              <div className="mt-3 space-y-3">
                <div>
                  <div className="mb-2 text-xs font-black text-[#4b3d2f]">公共图像</div>
                  {renderSlotGrid('common', project.common.images, 'image')}
                </div>
                {renderUploadGroup('common', 'video', '公共视频')}
                {renderUploadGroup('common', 'audio', '公共音频')}
              </div>
            </div>
          </div>
        </aside>

        {/* ---- 中：视频舞台 ---- */}
        <section className="flex min-h-0 flex-col gap-2">
          <div className="relative flex min-h-0 flex-1 items-center justify-center overflow-hidden rounded-xl border border-[#211d1a] bg-[#131110]">
            <div className="pointer-events-none absolute inset-0 bg-[radial-gradient(60%_55%_at_50%_42%,#3a3129_0%,#191512_62%,#100e0c_100%)]" />

            <div className="absolute left-3 top-3 z-10 flex max-w-[70%] items-center gap-2 rounded-lg border border-white/10 bg-black/55 px-2.5 py-1.5 text-[11px] text-[#e8dfd2]">
              <b className="shrink-0 font-black text-white">镜头 {String(selectedShotIndex + 1).padStart(2, '0')}</b>
              {selectedShot?.title && selectedShot.title !== `镜头 ${selectedShotIndex + 1}` && (
                <>
                  <span className="text-white/30">·</span>
                  <span className="truncate">{selectedShot.title}</span>
                </>
              )}
              <span className="text-white/30">·</span>
              <span className="shrink-0">{selectedShot?.durationSec || 0}s</span>
            </div>

            <div className="absolute right-3 top-3 z-10 flex gap-0.5 rounded-lg border border-white/10 bg-black/55 p-0.5">
              {(['shot', 'film'] as const).map((mode) => (
                <button
                  key={mode}
                  type="button"
                  onClick={() => setStageMode(mode)}
                  className={`rounded-md px-2.5 py-1 text-[10.5px] font-black transition ${stageMode === mode ? 'bg-[#efe6d8] text-[#221e19]' : 'text-[#b9aa97] hover:text-white'}`}
                >
                  {mode === 'shot' ? '镜头' : '成片'}
                </button>
              ))}
            </div>

            {stageVideo ? (
              <video key={stageVideo} src={stageVideo} controls autoPlay playsInline className="relative h-full w-full object-contain" />
            ) : (
              <div className="relative flex flex-col items-center gap-3 px-8 text-center">
                <div className="flex h-14 w-14 items-center justify-center rounded-full border border-white/15 bg-white/5 text-white/70"><Play size={20} className="ml-1" /></div>
                <p className="text-xs font-bold text-[#c9bba8]">
                  {isBusy ? statusText : stageMode === 'film' ? '成片生成完成后会在这里自动播放' : `镜头 ${selectedShotIndex + 1} 还没有生成结果`}
                </p>
                <p className="text-[11px] leading-5 text-[#7d6f60]">在右侧确认输出参数后开始生成；生成过程中这里的进度会实时更新。</p>
              </div>
            )}

            {isBusy && (
              <div className="absolute inset-x-0 bottom-0 z-10 border-t border-white/10 bg-black/70 px-4 py-2">
                <div className="mb-1 flex items-center justify-between text-[10.5px] font-bold text-[#cfc3b2]">
                  <span className="truncate">{statusText}</span>
                  <span className="shrink-0 pl-2">{progress}%</span>
                </div>
                <div className="h-1 overflow-hidden rounded-full bg-white/15">
                  <div className="h-full rounded-full bg-gradient-to-r from-[#e0b878] to-[#f0d3a0] transition-all" style={{ width: `${Math.min(100, Math.max(0, progress))}%` }} />
                </div>
              </div>
            )}
          </div>

          <div className="flex min-h-9 shrink-0 flex-wrap items-center gap-x-2.5 gap-y-1 rounded-lg border border-[#e6dbca] bg-white/85 px-3 py-1.5 text-[11px] text-[#7d6d59] shadow-sm">
            <span>比例 <b className="text-[#2c2721]">{project.output.aspectRatio.split(' ')[0]}</b></span>
            <span className="h-3 w-px bg-[#e6dbca]" />
            <span>分辨率 <b className="text-[#2c2721]">{getAspectOutput(project.output.aspectRatio, project.output.megapixels)}</b></span>
            <span className="h-3 w-px bg-[#e6dbca]" />
            <span>音频 <b className="text-[#2c2721]">{currentAudioLabel}</b></span>
            <span className="h-3 w-px bg-[#e6dbca]" />
            <span className="truncate">{stageMode === 'film' ? '成片预览' : `镜头 ${selectedShotIndex + 1} · 第 ${selectedBatch} 批`}</span>
            <div className="ml-auto flex shrink-0 items-center gap-1.5">
              {stageVideo && <button type="button" onClick={clearStageVideo} className="rounded-md border border-[#e6dbca] bg-white px-2 py-1 text-[10.5px] font-bold text-[#7a6856] transition hover:bg-[#fffaf2]">清空预览</button>}
              <button
                type="button"
                onClick={() => void mergeFilm(false)}
                disabled={isBusy}
                title="把各镜头当前片段（含之前生成的）按顺序拼成一条成片"
                className="rounded-md border border-[#e6dbca] bg-white px-2 py-1 text-[10.5px] font-bold text-[#7a6856] transition hover:bg-[#fffaf2] disabled:cursor-not-allowed disabled:opacity-50"
              >
                合成成片
              </button>
              <button
                type="button"
                onClick={() => startGenerate([selectedShotIndex])}
                disabled={isBusy}
                title={`只重新生成镜头 ${String(selectedShotIndex + 1).padStart(2, '0')}，其他镜头不动`}
                className="rounded-md border border-[#e6dbca] bg-white px-2 py-1 text-[10.5px] font-bold text-[#7a6856] transition hover:bg-[#fffaf2] disabled:cursor-not-allowed disabled:opacity-50"
              >
                只重跑本镜
              </button>
            </div>
          </div>
        </section>

        {/* ---- 右：输出与采样（影响整条片子） ---- */}
        <aside className="flex min-h-0 flex-col overflow-hidden rounded-xl border border-[#e6dbca] bg-white/85 shadow-sm">
          <div className="flex h-10 shrink-0 items-center gap-2 border-b border-[#f0e8db] px-3">
            <span className="text-xs font-black text-[#3f3125]">输出与采样</span>
            <span className="ml-auto rounded bg-[#f3ece0] px-1.5 py-0.5 text-[10px] font-black text-[#a8906f]">全局</span>
          </div>

          <div className="custom-scrollbar min-h-0 flex-1 space-y-3 overflow-y-auto px-3 py-3">
            <div>
              <label className="mb-1 block text-[11px] font-black text-[#7d6d59]">比例</label>
              <select value={project.output.aspectRatio} onChange={(event) => updateProject((current) => ({ ...current, output: { ...current.output, aspectRatio: event.target.value } }))} className="w-full rounded-lg border border-[#e4d8c4] bg-white px-2.5 py-2 text-xs outline-none focus:border-yellow-400">
                {ASPECT_RATIO_OPTIONS.map((item) => <option key={item} value={item}>{item}</option>)}
              </select>
            </div>

            <div>
              <label className="mb-1 flex items-center gap-1 text-[11px] font-black text-[#7d6d59]">分辨率 / megapixels <RecommendedBadge>推荐 0.8MP</RecommendedBadge></label>
              <select value={project.output.megapixels} onChange={(event) => updateProject((current) => ({ ...current, output: { ...current.output, megapixels: Number(event.target.value) } }))} className="w-full rounded-lg border border-[#e4d8c4] bg-white px-2.5 py-2 text-xs outline-none focus:border-yellow-400">
                {MEGAPIXEL_OPTIONS.map((item) => <option key={item.value} value={item.value}>{item.label}（{getAspectOutput(project.output.aspectRatio, item.value)}）</option>)}
              </select>
            </div>

            <fieldset disabled={isBusy} className="min-w-0">
              <legend className="mb-1 text-[11px] font-black text-[#7d6d59]">音频模式</legend>
              <div className="grid grid-cols-2 gap-1.5">
                {DIRECTOR_AUDIO_OPTIONS.map((option) => {
                  const checked = project.output.audioMode === option.value;
                  const icon = option.value === 'reference' ? <Mic size={14} /> : option.value === 'source'
                    ? <Music size={14} /> : option.value === 'mute' ? <VolumeX size={14} /> : <Wand2 size={14} />;
                  return <label key={option.value} className={`relative min-w-0 cursor-pointer rounded-lg border p-2 transition focus-within:ring-2 focus-within:ring-yellow-400 ${checked ? 'border-amber-400 bg-amber-50 shadow-sm' : 'border-[#e4d8c4] bg-white hover:border-amber-300 hover:bg-[#fffaf2]'} ${isBusy ? 'cursor-not-allowed opacity-60' : ''}`}>
                    <input type="radio" name="director-audio-mode" value={option.value} checked={checked}
                      onChange={() => updateProject((current) => ({ ...current, output: { ...current.output, audioMode: option.value } }))}
                      className="sr-only" />
                    <span className={`flex items-center gap-1.5 text-[11px] font-black ${checked ? 'text-amber-800' : 'text-[#4b3d2f]'}`}>
                      <span className="shrink-0">{icon}</span><span className="min-w-0 truncate">{option.label}</span>
                      {checked && <CheckCircle2 size={12} className="ml-auto shrink-0 text-amber-600" />}
                    </span>
                  </label>;
                })}
              </div>
              <p className="mt-1 text-[10px] leading-4 text-[#a8977f]">{DIRECTOR_AUDIO_OPTIONS.find((option) => option.value === project.output.audioMode)?.description}</p>
              {project.output.audioMode === 'reference' && <div className="mt-2 rounded-lg border border-violet-100 bg-violet-50/70 p-2 text-[10px] leading-4 text-violet-800">
                <p className="font-black">只参考音色，不照搬原音频的内容</p>
                <p>参考音频按镜头可选：有人物说话的镜头上传人声音频；没有人物或不需要音色参考的镜头可以留空。用 @音频1 / @音频2 / @音频3 指定音色；未指定时使用该镜头编号最前的一条。</p>
                {selectedVoice?.error
                  ? <p className="mt-1 font-bold text-amber-700"><AlertCircle size={11} className="mr-1 inline" />{selectedVoice.error}</p>
                  : selectedVoice?.references.length
                    ? selectedVoice.references.map((ref) => <p key={ref.index} className="mt-1 break-all font-bold">当前镜头音色来源：音频{ref.index + 1} · {ref.file.name}</p>)
                    : <p className="mt-1 font-bold text-violet-700">当前镜头未绑定参考音色，将按普通生成音频处理。</p>}
              </div>}
            </fieldset>

            <div className="space-y-1.5">
              <label className="flex items-center gap-2 rounded-lg bg-[#faf6ee] px-2 py-1.5 text-[11px] font-bold text-[#6e6155]">
                <input type="checkbox" checked={project.output.continuityEnabled} onChange={(event) => updateProject((current) => ({ ...current, output: { ...current.output, continuityEnabled: event.target.checked } }))} className="h-3.5 w-3.5" />
                段间引导
              </label>
              <label className="flex items-center gap-2 rounded-lg bg-[#faf6ee] px-2 py-1.5 text-[11px] font-bold text-[#6e6155]">
                <input type="checkbox" checked={project.runSelectEnabled} onChange={(event) => updateProject((current) => ({ ...current, runSelectEnabled: event.target.checked }))} className="h-3.5 w-3.5" />
                仅运行勾选镜头
              </label>
            </div>

            <div>
              <button type="button" onClick={() => setShowAdvancedParams((shown) => !shown)} aria-expanded={showAdvancedParams} className="flex w-full items-center justify-between gap-2 rounded-lg border border-[#eadfce] bg-[#f8f3eb] px-2.5 py-2 text-left transition hover:border-amber-300 hover:bg-[#fff6e8]">
                <span className="flex min-w-0 items-center gap-1.5 text-[11px] font-black text-[#4b3d2f]"><SlidersHorizontal size={13} className="shrink-0 text-[#c48a00]" />高级采样参数</span>
                <span className="flex shrink-0 items-center gap-1 text-[10px] font-bold text-[#8f7b66]">{showAdvancedParams ? '收起' : '展开'}<ChevronDown size={12} className={`transition-transform ${showAdvancedParams ? 'rotate-180' : ''}`} /></span>
              </button>
              {showAdvancedParams && <div className="mt-2">
              <div className="space-y-2">
                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <label className="mb-1 block text-[10px] font-black text-[#7d6d59]">CFG</label>
                    <input type="number" step="0.01" value={project.advanced.cfg} onChange={(event) => updateProject((current) => ({ ...current, advanced: { ...current.advanced, cfg: Number(event.target.value) } }))} className="w-full rounded-lg border border-[#e4d8c4] bg-white px-2 py-1.5 text-xs outline-none focus:border-yellow-400" />
                  </div>
                  <div>
                    <label className="mb-1 block text-[10px] font-black text-[#7d6d59]">Seed</label>
                    <input type="number" value={project.advanced.seed} onChange={(event) => updateProject((current) => ({ ...current, advanced: { ...current.advanced, seed: Number(event.target.value) } }))} className="w-full rounded-lg border border-[#e4d8c4] bg-white px-2 py-1.5 text-xs outline-none focus:border-yellow-400" />
                  </div>
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <label className="mb-1 block text-[10px] font-black text-[#7d6d59]">Steps</label>
                    <input type="number" value={project.advanced.steps} onChange={(event) => updateProject((current) => ({ ...current, advanced: { ...current.advanced, steps: Number(event.target.value) } }))} className="w-full rounded-lg border border-[#e4d8c4] bg-white px-2 py-1.5 text-xs outline-none focus:border-yellow-400" />
                  </div>
                  <div>
                    <label className="mb-1 block text-[10px] font-black text-[#7d6d59]">Sampler</label>
                    <input value={project.advanced.sampler} onChange={(event) => updateProject((current) => ({ ...current, advanced: { ...current.advanced, sampler: event.target.value } }))} className="w-full rounded-lg border border-[#e4d8c4] bg-white px-2 py-1.5 text-xs outline-none focus:border-yellow-400" />
                  </div>
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <label className="mb-1 block text-[10px] font-black text-[#7d6d59]">Scheduler</label>
                    <input value={project.advanced.scheduler} onChange={(event) => updateProject((current) => ({ ...current, advanced: { ...current.advanced, scheduler: event.target.value } }))} className="w-full rounded-lg border border-[#e4d8c4] bg-white px-2 py-1.5 text-xs outline-none focus:border-yellow-400" />
                  </div>
                  <div>
                    <label className="mb-1 block text-[10px] font-black text-[#7d6d59]">连续帧数</label>
                    <input type="number" min={5} max={56} value={project.output.continuityOverlapFrames} onChange={(event) => updateProject((current) => ({ ...current, output: { ...current.output, continuityOverlapFrames: Number(event.target.value) } }))} className="w-full rounded-lg border border-[#e4d8c4] bg-white px-2 py-1.5 text-xs outline-none focus:border-yellow-400" />
                  </div>
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <label className="mb-1 block text-[10px] font-black text-[#7d6d59]">Video Shift</label>
                    <input type="number" step="0.01" value={project.advanced.shiftVideo} onChange={(event) => updateProject((current) => ({ ...current, advanced: { ...current.advanced, shiftVideo: Number(event.target.value) } }))} className="w-full rounded-lg border border-[#e4d8c4] bg-white px-2 py-1.5 text-xs outline-none focus:border-yellow-400" />
                  </div>
                  <div>
                    <label className="mb-1 block text-[10px] font-black text-[#7d6d59]">Audio Shift</label>
                    <input type="number" step="0.01" value={project.advanced.shiftAudio} onChange={(event) => updateProject((current) => ({ ...current, advanced: { ...current.advanced, shiftAudio: Number(event.target.value) } }))} className="w-full rounded-lg border border-[#e4d8c4] bg-white px-2 py-1.5 text-xs outline-none focus:border-yellow-400" />
                  </div>
                </div>
                <label className="flex items-center gap-2 rounded-lg bg-[#faf6ee] px-2 py-1.5 text-[10.5px] font-bold text-[#6e6155]">
                  <input type="checkbox" checked={project.advanced.clearVramBetweenSegments} onChange={(event) => updateProject((current) => ({ ...current, advanced: { ...current.advanced, clearVramBetweenSegments: event.target.checked } }))} className="h-3.5 w-3.5" />
                  段间清理显存
                </label>
                <label className="flex items-center gap-2 rounded-lg bg-[#faf6ee] px-2 py-1.5 text-[10.5px] font-bold text-[#6e6155]">
                  <input type="checkbox" checked={project.advanced.exportSourceImages} onChange={(event) => updateProject((current) => ({ ...current, advanced: { ...current.advanced, exportSourceImages: event.target.checked } }))} className="h-3.5 w-3.5" />
                  导出源图像
                </label>
              </div>
              </div>}
            </div>


            <details className="rounded-lg border border-[#eadfce] bg-[#fffaf2] p-2">
              <summary className="cursor-pointer text-[11px] font-black text-[#6e6155]">下载与自动保存</summary>
              <div className="mt-2">
                <PreviewToolbar
                  videoUrl={stageVideo}
                  onRegenerate={() => startGenerate(stageMode === 'film' ? undefined : [selectedShotIndex])}
                  onClear={() => setVideoUrl('')}
                />
              </div>
            </details>

            {/* 实时日志：任务状态、批次进度、片段就绪、错误 */}
            <div className="sticky bottom-0 z-10 rounded-lg border border-[#eadfce] bg-[#fffdf9] shadow-[0_-6px_14px_rgba(120,95,60,0.08)]">
              <div className="flex items-center justify-between px-2 py-1.5">
                <span className="text-[11px] font-black text-[#6e6155]">实时日志</span>
                <span className="flex items-center gap-2">
                  <span className="text-[9.5px] font-bold text-[#c0ad96]">{logs.length ? `${logs.length} 条` : ''}</span>
                  <button type="button" onClick={() => setLogs([])} className="text-[10px] font-bold text-[#a8977f] transition hover:text-[#5d4f3f]">清空</button>
                </span>
              </div>
              <div ref={logBoxRef} className="custom-scrollbar max-h-[120px] overflow-y-auto border-t border-[#f0e8db] px-2 py-1.5 font-mono text-[10px] leading-[15px]">
                {logs.length === 0
                  ? <p className="text-[#c0ad96]">暂无日志。开始生成后会在这里显示实时进度。</p>
                  : logs.map((line) => (
                    <p
                      key={line.id}
                      className={`break-all whitespace-pre-wrap ${line.level === 'error' ? 'text-red-600' : line.level === 'warn' ? 'text-amber-700' : 'text-[#7a6856]'}`}
                    >
                      <span className="text-[#b7a692]">{line.time}</span> {line.text}
                    </p>
                  ))}
              </div>
            </div>
          </div>

          <div className="shrink-0 space-y-2 border-t border-[#f0e8db] px-3 py-2.5">
            <div className="flex items-center justify-between text-[10.5px] font-bold text-[#8b7a65]">
              <span className="truncate pr-2">{statusText}</span>
              <span className="flex shrink-0 items-center gap-2">
                {activeDirectorTask && (
                  <button type="button" onClick={() => void cancelActiveDirectorTask()} className="rounded border border-red-200 bg-red-50 px-1.5 py-0.5 text-[10px] font-bold text-red-600 transition hover:bg-red-100">取消任务</button>
                )}
                <span>{progress}%</span>
              </span>
            </div>
            <button type="button" onClick={() => startGenerate()} disabled={isBusy} className={`flex w-full items-center justify-center gap-2 rounded-lg px-4 py-2.5 text-xs font-black shadow-sm transition ${isBusy ? 'cursor-not-allowed bg-[#d8cbb8] text-white' : 'breath-lamp-amber bg-gradient-to-r from-yellow-400 to-orange-300 text-[#3f3125] hover:scale-[1.01] hover:shadow-md'}`}>
              {isBusy ? <Loader2 size={16} className="animate-spin" /> : <Play size={16} />}
              {isBusy ? '正在加入队列...' : `开始生成（${totalRunCount} 个镜头）`}
            </button>
            <button
              type="button"
              onClick={() => startGenerate([selectedShotIndex])}
              disabled={isBusy}
              className="w-full rounded-lg border border-[#e6dbca] bg-white px-3 py-1.5 text-[11px] font-black text-[#7a6856] transition hover:bg-[#fffaf2] disabled:cursor-not-allowed disabled:opacity-50"
            >
              只重跑镜头 {String(selectedShotIndex + 1).padStart(2, '0')}（其他镜头不动）
            </button>
            <p className="text-center text-[10px] leading-4 text-[#a8977f]">素材分批上传，每批最多 5 个镜头 · 共 {totalRunCount} 个镜头参与运行</p>
            {uploadPhase === 'upload' && <button type="button" onClick={() => uploadControllerRef.current?.abort()} className="w-full rounded-lg border border-red-200 bg-red-50 px-3 py-1.5 text-[11px] font-bold text-red-600">取消上传</button>}
            {status === 'error' && <div className="rounded-lg border border-red-100 bg-red-50 p-2 text-[11px] font-bold leading-5 text-red-700"><AlertCircle size={12} className="mr-1 inline" />{statusText}</div>}
            {status === 'completed' && <div className="rounded-lg border border-emerald-100 bg-emerald-50 p-2 text-[11px] font-bold leading-5 text-emerald-700"><CheckCircle2 size={12} className="mr-1 inline" />导演台结果已完成</div>}
          </div>
        </aside>
      </section>

      {/* ============ 底部：镜头轨道（固定高度，可拖拽排序） ============ */}
      <footer className="m-2.5 mt-2 flex h-[172px] shrink-0 flex-col overflow-hidden rounded-xl border border-[#e6dbca] bg-white/85 shadow-sm">
        <div className="flex h-9 shrink-0 items-center gap-2 border-b border-[#f0e8db] px-3">
          <span className="text-xs font-black text-[#3f3125]">镜头轨道</span>
          <span className="text-[10.5px] font-bold text-[#a8977f]">{project.shots.length} 个镜头 · 总时长 {formatDuration(totalDuration)} · 运行 {totalRunCount}</span>
          <span className="hidden text-[10px] font-bold text-[#c0ad96] xl:inline">拖动卡片可调整顺序</span>
          <div className="ml-auto flex items-center gap-2">
            {selectedShotIds.length > 0 && (
              <div className="flex items-center gap-1.5 rounded-lg border border-[#e6d3b3] bg-[#fff8ec] px-2 py-0.5">
                <span className="text-[10.5px] font-black text-[#a36d00]">已选 {selectedShotIds.length}</span>
                <button
                  type="button"
                  onClick={() => void optimizeSelectedShots()}
                  disabled={batchBusy}
                  className="rounded bg-yellow-400 px-2 py-[3px] text-[10px] font-black text-yellow-950 transition hover:bg-yellow-300 disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {batchBusy ? '优化中…' : '批量优化提示词'}
                </button>
                <button
                  type="button"
                  onClick={deleteSelectedShots}
                  disabled={batchBusy}
                  className="rounded border border-red-200 bg-red-50 px-2 py-[3px] text-[10px] font-bold text-red-600 transition hover:bg-red-100 disabled:cursor-not-allowed disabled:opacity-60"
                >
                  批量删除
                </button>
                <button
                  type="button"
                  onClick={() => { setSelectedShotIds([]); setBatchText(''); }}
                  className="px-1 text-[10px] font-bold text-[#a8977f] transition hover:text-[#5d4f3f]"
                >
                  取消
                </button>
              </div>
            )}
            {batchText && <span className="max-w-[260px] truncate text-[10px] font-bold text-[#a36d00]">{batchText}</span>}
            <button
              type="button"
              onClick={toggleSelectAllShots}
              className="rounded-full border border-[#e6dbca] bg-white px-2.5 py-1 text-[10.5px] font-bold text-[#7a6856] transition hover:border-[#c19a63] hover:text-[#a36d00]"
            >
              {allShotsSelected ? '取消全选' : '全选'}
            </button>
            <button type="button" onClick={addShot} className="inline-flex items-center gap-1 rounded-full bg-yellow-400 px-2.5 py-1 text-[11px] font-black text-yellow-950 transition hover:bg-yellow-300">
              <Plus size={13} />新增镜头
            </button>
          </div>
        </div>
        <div className="flex min-h-0 flex-1 items-stretch gap-2 p-2">
          <div className="relative min-h-0 min-w-0 flex-1 overflow-hidden">
            <div ref={stripRef} className="custom-scrollbar flex h-full min-h-0 items-stretch gap-2 overflow-x-auto overflow-y-hidden pb-1">
              {project.shots.map((shot, index) => {
                const shotNo = index + 1;
                const shotVideo = shotVideos[shot.id];
                const dragging = dragIndex === index;
                const dropTarget = dragOverIndex === index && dragIndex !== null && dragIndex !== index;
                const isGenerating = generatingShotNo === shotNo;
                const isSelected = isShotSelected(shot.id);
                const isCurrent = index === selectedShotIndex;
                const isDone = completedShotNos.has(shotNo) || Boolean(shotVideo);
                return (
                  <div
                    key={shot.id}
                    role="button"
                    tabIndex={0}
                    draggable
                    onDragStart={(event) => {
                      setDragIndex(index);
                      event.dataTransfer.effectAllowed = 'move';
                      event.dataTransfer.setData('text/plain', String(index));
                    }}
                    onDragOver={(event) => {
                      event.preventDefault();
                      event.dataTransfer.dropEffect = 'move';
                      if (dragOverIndex !== index) setDragOverIndex(index);
                    }}
                    onDrop={(event) => {
                      event.preventDefault();
                      const raw = Number(event.dataTransfer.getData('text/plain'));
                      const from = Number.isFinite(raw) ? raw : dragIndex;
                      if (from !== null) moveShot(from, index);
                      setDragIndex(null);
                      setDragOverIndex(null);
                    }}
                    onDragEnd={() => { setDragIndex(null); setDragOverIndex(null); }}
                    onClick={() => setSelectedShotIndex(index)}
                    onKeyDown={(event) => {
                      if (event.key === 'Enter' || event.key === ' ') {
                        event.preventDefault();
                        setSelectedShotIndex(index);
                      }
                    }}
                    title={`${shot.title || '未命名镜头'} · 拖动可调整顺序`}
                    className={`relative flex h-full w-[146px] shrink-0 cursor-pointer flex-col gap-1 rounded-lg bg-[#fffdf9] p-1 outline-none transition ${isGenerating ? 'director-shot-live' : ''} ${isCurrent ? 'border-2 border-[#2c2721] bg-[#fffaf2] shadow-[0_6px_16px_rgba(44,39,33,0.18)]' : isSelected ? 'border border-[#c98a2e] bg-[#fffaf2]' : dropTarget ? 'border border-[#c19a63]' : 'border border-[#e6dbca] hover:border-[#d6c7b1]'} ${dragging ? 'opacity-40' : ''}`}
                  >
                    {isCurrent && <span className="pointer-events-none absolute inset-x-0 top-0 z-10 h-[3px] rounded-t-lg bg-[#c98a2e]" />}
                    <div className="relative min-h-[54px] w-full flex-1 overflow-hidden rounded-md bg-[#1b1815]">
                      {shotVideo
                        ? <video src={shotVideo} muted preload="metadata" className="h-full w-full object-cover" />
                        : <div className="flex h-full w-full items-center justify-center bg-gradient-to-br from-[#34302a] to-[#201d19] text-[10px] font-bold text-[#7d6f60]">待生成</div>}
                      {isGenerating && <span className="director-shot-sweep" />}
                      <span className="absolute left-1 top-1 rounded bg-black/60 px-1.5 py-0.5 text-[9px] font-black text-white">{String(index + 1).padStart(2, '0')}</span>
                      <button
                        type="button"
                        onClick={(event) => { event.stopPropagation(); toggleShotSelected(shot.id); }}
                        onMouseDown={(event) => event.stopPropagation()}
                        title={isSelected ? '取消选择这个镜头' : '选择这个镜头（可批量优化/删除）'}
                        aria-pressed={isSelected}
                        className={`absolute right-1 top-1 z-10 flex h-[16px] w-[16px] items-center justify-center rounded-[4px] border transition ${isSelected ? 'border-[#c98a2e] bg-[#c98a2e] text-white' : 'border-white/70 bg-black/45 text-transparent hover:border-white hover:bg-black/70'}`}
                      >
                        <Check size={10} strokeWidth={3.5} />
                      </button>
                      {isGenerating && <span className="absolute bottom-1 left-1 flex items-center gap-1 rounded bg-[#c98a2e] px-1.5 py-0.5 text-[9px] font-black text-white"><span className="h-1 w-1 animate-pulse rounded-full bg-white" />生成中</span>}
                      <span className="absolute bottom-1 right-1 rounded bg-black/60 px-1 py-0.5 text-[9px] font-bold text-white">{shot.durationSec}s</span>
                      {!shot.runEnabled && <span className="absolute inset-0 flex items-center justify-center bg-black/55 text-[9px] font-black text-white/85">跳过</span>}
                    </div>
                    <div className="flex items-center gap-1 px-0.5">
                      <span className="truncate text-[10px] font-bold text-[#5d5145]">{shot.title || '未命名镜头'}</span>
                      <span className={`ml-auto h-1.5 w-1.5 shrink-0 rounded-full ${isGenerating ? 'animate-pulse bg-[#c98a2e]' : isDone ? 'bg-emerald-500' : 'bg-[#cfc0aa]'}`} />
                    </div>
                    <div className="flex gap-1">
                      <button
                        type="button"
                        onClick={(event) => { event.stopPropagation(); duplicateShot(index); }}
                        title="复制这个镜头"
                        className="flex flex-1 items-center justify-center gap-0.5 rounded border border-[#e6dbca] bg-white py-1 text-[10px] font-bold text-[#7a6856] transition hover:border-[#c19a63] hover:text-[#a36d00]"
                      >
                        <CopyPlus size={10} />复制
                      </button>
                      <button
                        type="button"
                        onClick={(event) => { event.stopPropagation(); removeShot(index); }}
                        title="删除这个镜头"
                        className="flex flex-1 items-center justify-center gap-0.5 rounded border border-[#f0d5cf] bg-white py-1 text-[10px] font-bold text-red-500 transition hover:border-red-300 hover:bg-red-50"
                      >
                        <Trash2 size={10} />删除
                      </button>
                    </div>
                  </div>
                );
              })}
              <button
                type="button"
                onClick={addShot}
                title="新增镜头"
                className="flex w-[62px] shrink-0 flex-col items-center justify-center gap-1 rounded-lg border border-dashed border-[#d6c7b1] bg-[#fdfaf4] text-[#b09a80] transition hover:border-[#c19a63] hover:bg-[#fffaf2] hover:text-[#c19a63]"
              >
                <Plus size={18} />
                <span className="text-[9.5px] font-bold leading-none">新增镜头</span>
              </button>
            </div>
            {trackScroll.left && (
              <div className="pointer-events-none absolute inset-y-0 left-0 z-10 flex w-9 items-center bg-gradient-to-r from-white via-white/85 to-transparent">
                <button
                  type="button"
                  onClick={() => scrollTrack(-1)}
                  title="向前翻"
                  className="pointer-events-auto ml-0.5 flex h-9 w-6 items-center justify-center rounded-md border border-[#e0d5c6] bg-white/95 text-[#7a6856] shadow-sm transition hover:text-[#2c2721]"
                >
                  <ChevronLeft size={15} />
                </button>
              </div>
            )}
            {trackScroll.right && (
              <div className="pointer-events-none absolute inset-y-0 right-0 z-10 flex w-9 items-center justify-end bg-gradient-to-l from-white via-white/85 to-transparent">
                <button
                  type="button"
                  onClick={() => scrollTrack(1)}
                  title="向后翻"
                  className="pointer-events-auto mr-0.5 flex h-9 w-6 items-center justify-center rounded-md border border-[#e0d5c6] bg-white/95 text-[#7a6856] shadow-sm transition hover:text-[#2c2721]"
                >
                  <ChevronRight size={15} />
                </button>
              </div>
            )}
          </div>
        </div>
      </footer>
    </main>
  );
};

export default DirectorPage;

