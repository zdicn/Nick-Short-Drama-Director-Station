import { useEffect, useMemo, useRef, useState } from 'react';
import { AlertCircle, CheckCircle2, ChevronDown, ChevronUp, Clapperboard, Loader2, Music, Play, Plus, RotateCcw, Trash2, X } from 'lucide-react';
import PixModelPlatformLink from './PixModelPlatformLink';
import LocalH3OptimizerButton from './LocalH3OptimizerButton';
import PreviewToolbar from './PreviewToolbar';
import SystemStatusBar from './SystemStatusBar';
import TaskQueuePanel from './TaskQueuePanel';
import { StepTitle } from './FormBits';
import { friendlyError, getApiBase } from './uiUtils';
import { restoreFileSlots, serializeFileSlots, usePersistentState } from './draftPersistence';
import { fileDropProps } from './fileDrop';
import { SHORT_DRAMA_IMPORT_EVENT, type ShortDramaDraftAsset, type ShortDramaDraftProject } from './shortDramaDraftBus';

import HelpButton from './HelpButton';

type Kind = 'image' | 'video' | 'audio';
type Asset = {
  id: string;
  slot: number;
  file: File;
  previewUrl: string;
  duration?: number;
  width?: number;
  height?: number;
};
type VideoAsset = Asset & {
  trimStart: number;
  start: number;
  referenceMode: 'guide' | 'edit' | 'boundary';
  hasAudio: boolean;
};
type AudioAsset = Asset & { trimStart: number; duration?: number };
type Segment = {
  id: string;
  startFrame: number;
  endFrame: number;
  prompt: string;
  images: string[];
  audios: string[];
  durationSeconds: number;
};

const FPS = 24;
const MAX_IMAGES = 9;
const MAX_VIDEOS = 3;
const MAX_AUDIOS = 3;
const createId = (prefix: string) => `${prefix}-${globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(16).slice(2)}`}`;
const alignFrames = (seconds: number) => Math.max(5, 5 + 17 * Math.round((Math.max(5 / FPS, seconds) * FPS - 5) / 17));
const validGuideFrames = (seconds: number) => {
  let requested = Math.round(Math.max(1 / FPS, seconds) * FPS);
  if (requested < 5) return 1;
  while (requested > 1 && requested % 17 !== 5) requested -= 1;
  return Math.max(1, requested);
};
const clampOverlapFrames = (requested: number, segmentLength: number) => {
  if (segmentLength <= 1) return 0;
  let frames = Math.min(Math.max(1, requested), Math.max(1, segmentLength - 1));
  if (frames < 5) return 1;
  while (frames > 1 && frames % 17 !== 5) frames -= 1;
  return Math.max(1, frames);
};
const secondsFromFrames = (frames: number) => frames / FPS;
const formatDuration = (seconds: number) => `${Math.max(0, seconds).toFixed(2)}s`;
const fileKind = (file: File): Kind | null => file.type.startsWith('image/') ? 'image' : file.type.startsWith('video/') ? 'video' : file.type.startsWith('audio/') ? 'audio' : null;
const materialRefs = (prompt: string) => {
  const collect = (pattern: RegExp, max: number) => {
    const result = new Set<number>();
    for (const match of prompt.matchAll(pattern)) {
      const value = Number(match[1]);
      if (Number.isInteger(value) && value >= 1 && value <= max) result.add(value);
    }
    return result;
  };
  return {
    images: collect(/@图像([1-9])(?!\d)/g, MAX_IMAGES),
    videos: collect(/@视频([1-3])(?!\d)/g, MAX_VIDEOS),
    audios: collect(/@音频([1-3])(?!\d)/g, MAX_AUDIOS),
  };
};
const ShortDramaWorkbenchPage = () => {
  const [images, setImages] = usePersistentState<Asset[]>('short-drama:images', [], { serialize: serializeFileSlots, deserialize: (value) => restoreFileSlots(value as Asset[]) });
  const [videos, setVideos] = usePersistentState<VideoAsset[]>('short-drama:videos', [], { serialize: serializeFileSlots, deserialize: (value) => restoreFileSlots(value as VideoAsset[]) });
  const [audios, setAudios] = usePersistentState<AudioAsset[]>('short-drama:audios', [], { serialize: serializeFileSlots, deserialize: (value) => restoreFileSlots(value as AudioAsset[]) });
  const [segments, setSegments] = usePersistentState<Segment[]>('short-drama:segments', () => [{
    id: createId('segment'),
    startFrame: 0,
    endFrame: alignFrames(5),
    prompt: '',
    images: [],
    audios: [],
    durationSeconds: 5,
  }]);
  const [generationSeconds, setGenerationSeconds] = usePersistentState('short-drama:generation-seconds', 5);
  const [overlapSeconds] = useState(0.92);
  const [selectionStart] = useState(0);
  const [width, setWidth] = usePersistentState('short-drama:width', 1536);
  const [height, setHeight] = usePersistentState('short-drama:height', 960);
  const [videoAudioEnabled, setVideoAudioEnabled] = usePersistentState('short-drama:video-audio-enabled', true);
  const [secondPass, setSecondPass] = usePersistentState('short-drama:second-pass', true);
  const [secondPassHighSteps, setSecondPassHighSteps] = usePersistentState('short-drama:second-pass-high-steps', 2);
  const [seed, setSeed] = usePersistentState('short-drama:seed', 42);
  const [continueAudioLatent, setContinueAudioLatent] = usePersistentState('short-drama:continue-audio-latent', true);
  const [refImageSize, setRefImageSize] = usePersistentState('short-drama:ref-image-size', 'match');
  const [steps, setSteps] = usePersistentState('short-drama:steps', 8);
  const [sampler, setSampler] = usePersistentState('short-drama:sampler', 'euler');
  const [scheduler, setScheduler] = usePersistentState('short-drama:scheduler', 'simple');
  const [status, setStatus] = useState<'idle' | 'pending' | 'error' | 'completed'>('idle');
  const [statusText, setStatusText] = useState('准备建立短剧时间线');
  const [progress, setProgress] = useState(0);
  const [taskIds, setTaskIds] = useState<string[]>([]);
  const [videoUrl, setVideoUrl] = useState('');
  const [videoCurrentTime, setVideoCurrentTime] = useState(0);
  const [videoDuration, setVideoDuration] = useState(0);
  const [localOptimizerBusy, setLocalOptimizerBusy] = useState(false);
  const [activeSegment, setActiveSegment] = usePersistentState('short-drama:active-segment', 0);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const segmentPromptRefs = useRef<Record<string, HTMLTextAreaElement | null>>({});
  const imageInputRef = useRef<HTMLInputElement | null>(null);
  const videoInputRef = useRef<HTMLInputElement | null>(null);
  const audioInputRef = useRef<HTMLInputElement | null>(null);
  const [pendingUploadSlot, setPendingUploadSlot] = useState<{ kind: Kind; slot: number } | null>(null);
  const [showReferenceVideos, setShowReferenceVideos] = usePersistentState('short-drama:show-reference-videos', false);
  const [showAudioSlots, setShowAudioSlots] = usePersistentState('short-drama:show-audio-slots', false);
  const [showOutputParams, setShowOutputParams] = usePersistentState('short-drama:show-output-params', false);
  const [assetPickerSegmentId, setAssetPickerSegmentId] = useState('');

  const busy = status === 'pending' || localOptimizerBusy;
  const rawOverlapFrames = useMemo(() => validGuideFrames(overlapSeconds), [overlapSeconds]);
  const forcedOverlapFrames = useMemo(() => clampOverlapFrames(rawOverlapFrames, alignFrames(5)), [rawOverlapFrames]);

  const inputRefForKind = (kind: Kind) => (
    kind === 'image' ? imageInputRef : kind === 'video' ? videoInputRef : audioInputRef
  );

  const openUpload = (kind: Kind, slot?: number) => {
    setPendingUploadSlot(slot ? { kind, slot } : null);
    inputRefForKind(kind).current?.click();
  };

  const addFiles = (kind: Kind, selectedFiles: File[], targetSlot?: number) => {
    const limit = kind === 'image' ? MAX_IMAGES : kind === 'video' ? MAX_VIDEOS : MAX_AUDIOS;
    const currentItems = kind === 'image' ? images : kind === 'video' ? videos : audios;
    const occupied = new Set(currentItems.map((item) => item.slot));
    const requestedSlot = targetSlot ?? (pendingUploadSlot?.kind === kind ? pendingUploadSlot.slot : undefined);
    const availableSlots = Array.from({ length: limit }, (_, index) => index + 1)
      .filter((slot) => slot === requestedSlot || !occupied.has(slot));
    // The first dropped image belongs to the card it landed on, even if
    // earlier slots are empty. Further files can fill other empty slots.
    if (requestedSlot && availableSlots.includes(requestedSlot)) {
      availableSlots.splice(availableSlots.indexOf(requestedSlot), 1);
      availableSlots.unshift(requestedSlot);
    }
    const files = selectedFiles.slice(0, availableSlots.length);

    if (selectedFiles.length > files.length) {
      alert(`该类型最多保留 ${limit} 个固定素材卡槽，超出的文件未添加`);
    }

    const validFiles = files.filter((file) => {
      const detected = fileKind(file);
      if (detected !== kind) {
        alert(`请上传${kind === 'image' ? '图像' : kind === 'video' ? '视频' : '音频'}文件`);
        return false;
      }
      return true;
    });
    const nextItems = validFiles.map((file, index) => ({
      id: createId(kind),
      slot: availableSlots[index],
      file,
      previewUrl: URL.createObjectURL(file),
    }));
    const replacedIds = new Set(currentItems.filter((item) => nextItems.some((candidate) => candidate.slot === item.slot)).map((item) => item.id));

    if (kind === 'image') {
      setImages((items) => {
        const next = items.filter((item) => !nextItems.some((candidate) => candidate.slot === item.slot));
        nextItems.forEach((item) => next.push(item));
        return next.sort((a, b) => a.slot - b.slot);
      });
    } else if (kind === 'video') {
      setVideos((items) => {
        const next = items.filter((item) => !nextItems.some((candidate) => candidate.slot === item.slot));
        nextItems.forEach((item) => next.push({ ...item, trimStart: 0, start: 0, referenceMode: 'guide', hasAudio: true }));
        return next.sort((a, b) => a.slot - b.slot);
      });
    } else {
      setAudios((items) => {
        const next = items.filter((item) => !nextItems.some((candidate) => candidate.slot === item.slot));
        nextItems.forEach((item) => next.push({ ...item, trimStart: 0, duration: 0 }));
        return next.sort((a, b) => a.slot - b.slot);
      });
    }
    if (kind === 'image' && nextItems.length) {
      const addedIds = nextItems.map((item) => item.id);
      setSegments((items) => items.map((segment) => ({
        ...segment,
        images: [...segment.images.filter((id) => !replacedIds.has(id)), ...addedIds.filter((id) => !segment.images.includes(id))],
      })));
    }
    if (kind === 'audio' && nextItems.length) {
      const addedIds = nextItems.map((item) => item.id);
      setSegments((items) => items.map((segment) => ({
        ...segment,
        audios: [...segment.audios.filter((id) => !replacedIds.has(id)), ...addedIds.filter((id) => !segment.audios.includes(id))],
      })));
    }
    setPendingUploadSlot(null);
  };

  const removeAsset = (kind: Kind, id: string) => {
    if (kind === 'image') {
      setImages((items) => {
        const target = items.find((item) => item.id === id);
        if (target?.previewUrl) URL.revokeObjectURL(target.previewUrl);
        return items.filter((item) => item.id !== id);
      });
    } else if (kind === 'video') {
      setVideos((items) => {
        const target = items.find((item) => item.id === id);
        if (target?.previewUrl) URL.revokeObjectURL(target.previewUrl);
        return items.filter((item) => item.id !== id);
      });
    } else {
      setAudios((items) => {
        const target = items.find((item) => item.id === id);
        if (target?.previewUrl) URL.revokeObjectURL(target.previewUrl);
        return items.filter((item) => item.id !== id);
      });
    }
    setSegments((items) => items.map((segment) => ({
      ...segment,
      images: kind === 'image' ? segment.images.filter((value) => value !== id) : segment.images,
      audios: kind === 'audio' ? segment.audios.filter((value) => value !== id) : segment.audios,
    })));
  };

  const updateVideo = (id: string, patch: Partial<VideoAsset>) => setVideos((items) => items.map((item) => item.id === id ? { ...item, ...patch } : item));
  const updateAudio = (id: string, patch: Partial<AudioAsset>) => setAudios((items) => items.map((item) => item.id === id ? { ...item, ...patch } : item));

  const reflowSegments = (items: Segment[], overlapFrames = forcedOverlapFrames) => {
    let previousEnd = 0;
    return items.map((segment, index) => {
      const durationSeconds = Math.max(5 / FPS, Number(segment.durationSeconds) || secondsFromFrames(segment.endFrame - segment.startFrame) || 5);
      const length = alignFrames(durationSeconds);
      const overlap = index === 0 ? 0 : clampOverlapFrames(overlapFrames, length);
      const startFrame = index === 0 ? 0 : Math.max(0, previousEnd - overlap);
      const endFrame = startFrame + length;
      previousEnd = endFrame;
      return { ...segment, startFrame, endFrame, durationSeconds: secondsFromFrames(length) };
    });
  };

  useEffect(() => {
    const handleShortDramaImport = (event: Event) => {
      const detail = (event as CustomEvent<ShortDramaDraftProject>).detail;
      if (!detail || !detail.segments?.length) return;
      const hasExistingContent = images.length > 0 || videos.length > 0 || audios.length > 0 ||
        segments.some((segment) => segment.prompt.trim() || segment.images.length || segment.audios.length);
      if (hasExistingContent && !window.confirm(
        detail.importMode === 'merge'
          ? '将把当前镜头合并到长视频生成流水台，若镜头 ID 相同会更新该镜头。是否继续？'
          : '回填将替换长视频生成流水台当前的素材和分段内容。是否继续？',
      )) return;

      const toImage = (asset: ShortDramaDraftAsset, slot: number): Asset => ({
        id: asset.key, slot, file: asset.file, previewUrl: asset.previewUrl,
      });
      const toVideo = (asset: ShortDramaDraftAsset, slot: number): VideoAsset => ({
        id: asset.key, slot, file: asset.file, previewUrl: asset.previewUrl,
        trimStart: 0, start: 0, referenceMode: 'guide', hasAudio: true,
      });
      const toAudio = (asset: ShortDramaDraftAsset, slot: number): AudioAsset => ({
        id: asset.key, slot, file: asset.file, previewUrl: asset.previewUrl,
        trimStart: 0, duration: 0,
      });

      const mergeAssets = <T extends Asset>(
        current: T[],
        incoming: ShortDramaDraftAsset[],
        limit: number,
        convert: (asset: ShortDramaDraftAsset, slot: number) => T,
      ) => {
        const next = [...current];
        const byKey = new Map(next.map((asset) => [asset.id, asset]));
        for (const asset of incoming) {
          if (byKey.has(asset.key)) continue;
          const used = new Set(next.map((item) => item.slot));
          const slot = Array.from({ length: limit }, (_, index) => index + 1).find((value) => !used.has(value));
          if (!slot) throw new Error(`长视频生成流水台该类型素材最多支持 ${limit} 个，无法继续回填`);
          const converted = convert(asset, slot);
          next.push(converted);
          byKey.set(asset.key, converted);
        }
        return { next: next.sort((a, b) => a.slot - b.slot), byKey };
      };

      try {
        const imageResult = detail.importMode === 'replace'
          ? { next: detail.images.map((asset, index) => toImage(asset, index + 1)), byKey: new Map(detail.images.map((asset, index) => [asset.key, toImage(asset, index + 1)])) }
          : mergeAssets(images, detail.images, MAX_IMAGES, toImage);
        const videoResult = detail.importMode === 'replace'
          ? { next: detail.videos.map((asset, index) => toVideo(asset, index + 1)), byKey: new Map(detail.videos.map((asset, index) => [asset.key, toVideo(asset, index + 1)])) }
          : mergeAssets(videos, detail.videos, MAX_VIDEOS, toVideo);
        const audioResult = detail.importMode === 'replace'
          ? { next: detail.audios.map((asset, index) => toAudio(asset, index + 1)), byKey: new Map(detail.audios.map((asset, index) => [asset.key, toAudio(asset, index + 1)])) }
          : mergeAssets(audios, detail.audios, MAX_AUDIOS, toAudio);

        const mapKeys = (keys: string[], map: Map<string, Asset>) => keys
          .map((key) => map.get(key)?.id)
          .filter((id): id is string => Boolean(id));
        const importedSegments = detail.segments.map((segment) => ({
          id: segment.id,
          startFrame: 0,
          endFrame: alignFrames(segment.durationSeconds),
          prompt: segment.prompt,
          images: mapKeys(segment.imageKeys, imageResult.byKey),
          audios: mapKeys(segment.audioKeys, audioResult.byKey),
          durationSeconds: segment.durationSeconds,
        }));
        const nextSegments = detail.importMode === 'replace'
          ? importedSegments
          : segments.map((segment) => {
            const replacement = importedSegments.find((item) => item.id === segment.id);
            return replacement || segment;
          }).concat(importedSegments.filter((item) => !segments.some((segment) => segment.id === item.id)));

        setImages(imageResult.next);
        setVideos(videoResult.next);
        setAudios(audioResult.next);
        setSegments(reflowSegments(nextSegments, forcedOverlapFrames));
        setActiveSegment(0);
        setVideoUrl('');
        setStatus('idle');
        setProgress(0);
        setStatusText(detail.importMode === 'merge' ? '镜头已回填，可检查后加入队列' : '已回填镜头、素材和提示词，可检查后加入队列');
      } catch (error) {
        alert(error instanceof Error ? error.message : '回填失败');
      }
    };
    window.addEventListener(SHORT_DRAMA_IMPORT_EVENT, handleShortDramaImport);
    return () => window.removeEventListener(SHORT_DRAMA_IMPORT_EVENT, handleShortDramaImport);
  }, [audios, forcedOverlapFrames, images, segments, videos]);

  useEffect(() => {
    if (!segments.length) return;
    const next = reflowSegments(segments, forcedOverlapFrames);
    const changed = next.some((item, index) => item.startFrame !== segments[index]?.startFrame || item.endFrame !== segments[index]?.endFrame);
    if (changed) setSegments(next);
  }, [forcedOverlapFrames]);

  useEffect(() => {
    if (!segments.length) return;
    setGenerationSeconds(secondsFromFrames(segments[segments.length - 1].endFrame));
  }, [segments]);

  const addSegment = () => {
    setSegments((items) => {
      const durationSeconds = 5;
      const segment: Segment = {
        id: createId('segment'),
        startFrame: 0,
        endFrame: alignFrames(durationSeconds),
        prompt: '',
        images: images.map((item) => item.id),
        audios: audios.map((item) => item.id),
        durationSeconds,
      };
      return reflowSegments([...items, segment], forcedOverlapFrames);
    });
    setActiveSegment(segments.length);
  };

  const updateSegmentDuration = (index: number, value: number) => {
    const durationSeconds = Math.max(5 / FPS, Number(value) || 5);
    setSegments((items) => reflowSegments(items.map((item, itemIndex) => itemIndex === index ? { ...item, durationSeconds } : item), forcedOverlapFrames));
  };

  const removeSegment = (index: number) => {
    setSegments((items) => {
      const next = items.filter((_, itemIndex) => itemIndex !== index);
      if (!next.length) {
        return [{
          id: createId('segment'),
          startFrame: 0,
          endFrame: alignFrames(5),
          prompt: '',
          images: images.map((item) => item.id),
          audios: audios.map((item) => item.id),
          durationSeconds: 5,
        }];
      }
      return reflowSegments(next, forcedOverlapFrames);
    });
    setActiveSegment((value) => Math.max(0, Math.min(value, segments.length - 2)));
  };

  const resolveSegmentImageIds = (segment: Segment) => {
    const refs = materialRefs(segment.prompt).images;
    if (refs.size) {
      return images
        .filter((asset) => refs.has(asset.slot))
        .sort((a, b) => a.slot - b.slot)
        .map((asset) => asset.id);
    }
    return segment.images.filter((id) => images.some((asset) => asset.id === id));
  };

  const resolveSegmentAudioIds = (segment: Segment) => {
    const refs = materialRefs(segment.prompt).audios;
    if (refs.size) {
      return audios
        .filter((asset) => refs.has(asset.slot))
        .sort((a, b) => a.slot - b.slot)
        .map((asset) => asset.id);
    }
    return segment.audios.filter((id) => audios.some((asset) => asset.id === id));
  };

  const segmentImageFiles = (segment: Segment) => {
    const selectedIds = new Set(resolveSegmentImageIds(segment));
    return Array.from({ length: MAX_IMAGES }, (_, slotIndex) => {
      const asset = images.find((candidate) => candidate.slot === slotIndex + 1);
      return asset && selectedIds.has(asset.id) ? asset.file : null;
    });
  };

  const segmentVideoFiles = (segment: Segment) => {
    const refs = materialRefs(segment.prompt).videos;
    return Array.from({ length: MAX_VIDEOS }, (_, slotIndex) => {
      const slot = slotIndex + 1;
      const asset = videos.find((candidate) => candidate.slot === slot);
      return asset && refs.has(slot) ? asset.file : null;
    });
  };

  const segmentAudioFiles = (segment: Segment) => {
    const selectedIds = new Set(resolveSegmentAudioIds(segment));
    return Array.from({ length: MAX_AUDIOS }, (_, slotIndex) => {
      const asset = audios.find((candidate) => candidate.slot === slotIndex + 1);
      return asset && selectedIds.has(asset.id) ? asset.file : null;
    });
  };

  const updateSegmentPrompt = (index: number, value: string) => {
    setSegments((items) => items.map((item, itemIndex) => itemIndex === index ? { ...item, prompt: value } : item));
  };

  const handleSegmentPromptChange = (index: number, event: React.ChangeEvent<HTMLTextAreaElement>) => {
    const value = event.target.value;
    updateSegmentPrompt(index, value);
    const cursor = event.target.selectionStart ?? value.length;
    setAssetPickerSegmentId(value[cursor - 1] === '@' ? segments[index]?.id || '' : '');
  };

  const insertMaterialToken = (index: number, token: string) => {
    const segment = segments[index];
    if (!segment) return;
    const textarea = segmentPromptRefs.current[segment.id];
    const start = textarea?.selectionStart ?? segment.prompt.length;
    const end = textarea?.selectionEnd ?? segment.prompt.length;
    const insertAt = segment.prompt[start - 1] === '@' && token.startsWith('@') ? start - 1 : start;
    const nextPrompt = `${segment.prompt.slice(0, insertAt)}${token} ${segment.prompt.slice(end)}`;
    updateSegmentPrompt(index, nextPrompt);
    setAssetPickerSegmentId('');
    window.requestAnimationFrame(() => {
      textarea?.focus();
      const cursor = insertAt + token.length + 1;
      textarea?.setSelectionRange(cursor, cursor);
    });
  };

  const projectJson = () => ({
    width, height, fps: FPS, generationSeconds, globalPrompt: '', videoAudioEnabled,
    secondPass, secondPassHighSteps, selection: { start: selectionStart, duration: generationSeconds },
    segmentation: { overlapSeconds, overlapFrames: forcedOverlapFrames },
    images: images.slice().sort((a, b) => a.slot - b.slot).map((item) => ({ id: item.id, slot: item.slot, assetId: item.id, name: item.file.name })),
    videos: videos.slice().sort((a, b) => a.slot - b.slot).map((item) => ({ id: item.id, slot: item.slot, assetId: item.id, name: item.file.name, start: item.start, duration: item.duration || 5, trimStart: item.trimStart, referenceMode: item.referenceMode, hasAudio: item.hasAudio })),
    audios: audios.slice().sort((a, b) => a.slot - b.slot).map((item) => ({ id: item.id, slot: item.slot, assetId: item.id, name: item.file.name, trimStart: item.trimStart, duration: item.duration })),
    segments: segments.map((item) => ({
      ...item,
      images: resolveSegmentImageIds(item),
      audios: resolveSegmentAudioIds(item),
      durationSec: item.durationSeconds,
    })),
    advanced: { seed, continueAudioLatent, refImageSize, steps, sampler, scheduler },
  });

  const segmentRanges = useMemo(() => {
    let cursor = 0;
    return segments.map((segment, index) => {
      const length = Math.max(0, secondsFromFrames(segment.endFrame - segment.startFrame));
      const overlap = index === 0
        ? 0
        : Math.max(0, secondsFromFrames(segments[index - 1].endFrame - segment.startFrame));
      const effectiveDuration = Math.max(1 / FPS, length - overlap);
      const range = {
        index,
        start: cursor,
        end: cursor + effectiveDuration,
        effectiveDuration,
        overlap,
      };
      cursor += effectiveDuration;
      return range;
    });
  }, [segments]);

  const activePlaybackSegment = useMemo(() => {
    if (!segmentRanges.length) return 0;
    const found = segmentRanges.find((range) => videoCurrentTime >= range.start && videoCurrentTime < range.end);
    return found?.index ?? segmentRanges.length - 1;
  }, [segmentRanges, videoCurrentTime]);

  const submit = async (regenerateFrom?: number) => {
    if (segments.some((segment) => !segment.prompt.trim())) return alert('请为每个分段填写提示词');
    if (regenerateFrom !== undefined && !taskIds[0]) {
      return alert('请先完成一次短剧生成，再使用“重新生成本段及后续”');
    }
    setStatus('pending');
    setProgress(3);
    setStatusText(regenerateFrom === undefined ? '正在加入长视频生成流水台队列...' : `正在重新生成第 ${regenerateFrom + 1} 段及后续...`);
    if (regenerateFrom === undefined) setVideoUrl('');
    try {
      const form = new FormData();
      const project = projectJson();
      const files = [...images, ...videos, ...audios];
      form.append('project_json', JSON.stringify(project));
      let endpoint = `${getApiBase()}/queue/short_drama_workbench`;
      if (regenerateFrom !== undefined) {
        endpoint = `${getApiBase()}/queue/short_drama_workbench/regenerate`;
        form.append('source_task_id', taskIds[0]);
        form.append('regenerate_from', String(regenerateFrom));
      } else {
        form.append('asset_ids', JSON.stringify(files.map((item) => item.id)));
        files.forEach((item) => form.append('asset_files', item.file));
      }
      const response = await fetch(endpoint, { method: 'POST', body: form });
      const data = await response.json();
      if (!response.ok || data.status !== 'success') throw new Error(data.detail || '提交失败');
      setTaskIds(data.task_id ? [data.task_id] : []);
      setStatus('idle'); setProgress(0); setStatusText('已加入队列，等待 ComfyUI 执行');
    } catch (error) {
      setStatus('error'); setStatusText(friendlyError(error instanceof Error ? error.message : error));
    }
  };

  const preview = (url: string) => {
    setVideoUrl(url);
    setVideoCurrentTime(0);
    setStatus('completed');
    setProgress(100);
    setStatusText('短剧视频已完成，正在播放');
  };
  const assetLabel = (kind: Kind, slot: number) => `${kind === 'image' ? '图像' : kind === 'video' ? '视频' : '音频'}${slot}`;
  const uploadCard = (kind: Kind, item: Asset) => (
    <div key={item.id} {...(kind === 'image' ? fileDropProps((files) => addFiles(kind, files, item.slot), busy) : {})} className="relative rounded-xl border border-[#eadfce] bg-white p-2 shadow-sm">
      <div className="mb-1 flex items-center justify-between gap-1 text-[11px] font-black text-[#4b3d2f]"><span>{assetLabel(kind, item.slot)}</span><button type="button" onClick={() => removeAsset(kind, item.id)} className="text-red-500"><X size={13} /></button></div>
      {kind === 'image' && <img src={item.previewUrl} alt={item.file.name} className="h-24 w-full rounded-lg object-cover" />}
      {kind === 'video' && <video src={item.previewUrl} controls onLoadedMetadata={(event) => updateVideo(item.id, { duration: event.currentTarget.duration })} className="h-24 w-full rounded-lg object-contain bg-black" />}
      {kind === 'audio' && <audio src={item.previewUrl} controls onLoadedMetadata={(event) => updateAudio(item.id, { duration: event.currentTarget.duration })} className="w-full" />}
      <div className="mt-1 truncate text-[10px] text-[#8f7b66]" title={item.file.name}>{item.file.name}</div>
      {kind === 'video' && <div className="mt-2 space-y-1">
        <select value={(item as VideoAsset).referenceMode} onChange={(event) => updateVideo(item.id, { referenceMode: event.target.value as VideoAsset['referenceMode'] })} className="w-full rounded border p-1 text-[10px]">
          <option value="guide">Fixed Guide · 固定引导</option><option value="edit">Editable Reference · 可编辑参考</option><option value="boundary">Boundary Only · 首尾边界</option>
        </select>
        <label className="flex items-center gap-1 text-[10px] text-[#8f7b66]"><input type="checkbox" checked={(item as VideoAsset).hasAudio} onChange={(event) => updateVideo(item.id, { hasAudio: event.target.checked })} />保留视频原声</label>
        <div className="grid grid-cols-2 gap-1"><input type="number" min="0" step="0.1" value={(item as VideoAsset).trimStart} onChange={(event) => updateVideo(item.id, { trimStart: Number(event.target.value) || 0 })} className="rounded border p-1 text-[10px]" placeholder="裁剪起点" /><input type="number" min="0" step="0.1" value={(item as VideoAsset).start} onChange={(event) => updateVideo(item.id, { start: Number(event.target.value) || 0 })} className="rounded border p-1 text-[10px]" placeholder="时间线位置" /></div>
      </div>}
      {kind === 'audio' && <div className="mt-2 grid grid-cols-2 gap-1"><input type="number" min="0" step="0.1" value={(item as AudioAsset).trimStart} onChange={(event) => updateAudio(item.id, { trimStart: Number(event.target.value) || 0 })} className="rounded border p-1 text-[10px]" placeholder="裁剪起点" /><input type="number" min="0" step="0.1" value={(item as AudioAsset).duration || 0} onChange={(event) => updateAudio(item.id, { duration: Number(event.target.value) || 0 })} className="rounded border p-1 text-[10px]" placeholder="使用秒数，0=完整" /></div>}
    </div>
  );

  const renderAssetSlot = (kind: Kind, slot: number) => {
    const items = kind === 'image' ? images : kind === 'video' ? videos : audios;
    const item = items.find((candidate) => candidate.slot === slot);
    if (item) return uploadCard(kind, item);
    return (
      <button
        type="button"
        key={`${kind}-empty-${slot}`}
        onClick={() => openUpload(kind, slot)}
        {...(kind === 'image' ? fileDropProps((files) => addFiles(kind, files, slot), busy) : {})}
        className="pix-upload-zone flex min-h-[132px] flex-col items-center justify-center rounded-xl border border-dashed border-[#d9c8ae] bg-[#fffaf2] p-3 text-center transition hover:border-yellow-400 hover:bg-yellow-50"
      >
        <Plus size={22} className="mb-1 text-[#c48a00]" />
        <span className="text-xs font-black text-[#7a6856]">{assetLabel(kind, slot)}</span>
        <span className="mt-1 text-[10px] text-[#a18a73]">拖入或点击上传</span>
      </button>
    );
  };


  return (
    <main className="flex h-screen flex-col overflow-hidden bg-[#f8f3eb] p-4">
      <div className="flex h-full min-h-0 flex-col gap-4">
        <section className="shrink-0 rounded-xl border border-[#eadfce] bg-white/85 p-4 shadow-sm">
          <div className="flex flex-col gap-3 xl:flex-row xl:items-start xl:justify-between">
            <div>
              <h2 className="flex items-center gap-2 text-2xl font-black text-[#3f3125]"><Clapperboard size={23} className="text-[#c48a00]" />长视频生成流水台<HelpButton tab="short-drama-workbench" /></h2>
              <p className="mt-1 text-sm leading-6 text-[#8f7b66]">长视频生成流水台把素材库、时间线、分段提示词和连续生成串成流程，适合按镜头组织短剧、广告和长内容成片。</p>
            </div>
            <PixModelPlatformLink />
          </div>
          <div className="mt-3"><SystemStatusBar /></div>
        </section>

        <section className="custom-scrollbar min-h-0 flex-1 overflow-y-auto rounded-xl border border-[#eadfce] bg-white/70 p-4 shadow-sm">
          <StepTitle step={1}>素材库</StepTitle>
          <div className="mb-2 text-xs leading-5 text-[#8f7b66]">图像、视频和音频按照素材编号绑定。空卡槽不会上传占位文件，上传后素材会显示在对应卡槽中。</div>
          <input ref={imageInputRef} type="file" accept="image/*" multiple onChange={(event) => { addFiles('image', Array.from(event.target.files || [])); event.target.value = ''; }} className="hidden" />
          <input ref={videoInputRef} type="file" accept="video/*" multiple onChange={(event) => { addFiles('video', Array.from(event.target.files || [])); event.target.value = ''; }} className="hidden" />
          <input ref={audioInputRef} type="file" accept="audio/*" multiple onChange={(event) => { addFiles('audio', Array.from(event.target.files || [])); event.target.value = ''; }} className="hidden" />

          <div className="mb-2 mt-3 text-[11px] font-black text-[#8f7b66]">图像素材卡槽</div>
          <div className="grid grid-cols-2 gap-2 md:grid-cols-3 lg:grid-cols-5 xl:grid-cols-9">{Array.from({ length: MAX_IMAGES }, (_, index) => renderAssetSlot('image', index + 1))}</div>
          <div className="mt-4 rounded-xl border border-[#eadfce] bg-white">
            <button type="button" onClick={() => setShowReferenceVideos((value) => !value)} className="flex w-full items-center justify-between gap-3 p-3 text-left">
              <span className="text-[11px] font-black text-[#8f7b66]">参考视频（不建议加，容易爆显存）</span><span className="text-xs font-black text-[#c48a00]">{showReferenceVideos ? '收起' : '展开'}</span>
            </button>
            {showReferenceVideos && <div className="grid gap-2 border-t border-[#eadfce] p-3 lg:grid-cols-3">{Array.from({ length: MAX_VIDEOS }, (_, index) => renderAssetSlot('video', index + 1))}</div>}
          </div>
          <div className="mt-3 rounded-xl border border-[#eadfce] bg-white">
            <button type="button" onClick={() => setShowAudioSlots((value) => !value)} className="flex w-full items-center justify-between gap-3 p-3 text-left">
              <span className="text-[11px] font-black text-[#8f7b66]">音频素材卡槽</span><span className="text-xs font-black text-[#c48a00]">{showAudioSlots ? '收起' : '展开'}</span>
            </button>
            {showAudioSlots && <div className="grid gap-2 border-t border-[#eadfce] p-3 lg:grid-cols-3">{Array.from({ length: MAX_AUDIOS }, (_, index) => renderAssetSlot('audio', index + 1))}</div>}
          </div>
          <div className="mt-4 rounded-xl border border-[#eadfce] bg-[#fffaf2] p-3">
            <div className="mb-2 text-xs font-black text-[#4b3d2f]">全局音频</div>
            <label className="flex items-center gap-2 text-xs font-bold text-[#6e6155]"><input type="checkbox" checked={videoAudioEnabled} onChange={(event) => setVideoAudioEnabled(event.target.checked)} />保留时间线视频原声</label>
            <p className="mt-1 text-[10px] leading-4 text-[#8f7b66]">关闭后，视频参考素材只提供画面，不会把原声带入最终视频。</p>
          </div>

          <StepTitle step={2}>时间线与分段</StepTitle>
          <div className="mb-2 rounded-xl border border-[#eadfce] bg-[#fffaf2] p-3 text-xs leading-5 text-[#8f7b66]">每个分段都是独立卡片。新增分段后，可以单独设置时长；后续分段会自动与上一段重叠。</div>
          <div className="mt-3 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {segments.map((segment, index) => (
              <div key={segment.id} className={`rounded-xl border p-3 ${index === activeSegment ? 'border-yellow-300 bg-yellow-50' : 'border-[#eadfce] bg-white'}`}>
                <div className="flex items-center justify-between gap-2">
                  <button type="button" onClick={() => setActiveSegment(index)} className="text-left text-sm font-black text-[#3f3125]">分段 {index + 1} · {formatDuration(secondsFromFrames(segment.startFrame))}～{formatDuration(secondsFromFrames(segment.endFrame))}</button>
                  <button type="button" onClick={() => removeSegment(index)} className="text-red-500" title="删除分段"><Trash2 size={14} /></button>
                </div>
                <div className="mt-2 grid gap-2 md:grid-cols-[180px_minmax(0,1fr)]">
                  <label className="text-[11px] font-bold text-[#6e6155]">本段时长（秒）<input type="number" min="0.21" max="150" step="0.1" value={segment.durationSeconds.toFixed(2)} onChange={(event) => updateSegmentDuration(index, Number(event.target.value))} className="mt-1 w-full rounded border p-2 font-normal" /></label>
                  <div className="rounded-lg bg-[#fffaf2] p-2 text-[10px] font-bold leading-4 text-[#8f7b66]">{segment.startFrame === 0 ? '从 0 秒开始' : `与上一段重叠 ${formatDuration(secondsFromFrames(Math.max(0, segments[index - 1].endFrame - segment.startFrame)))}`} · 当前 {formatDuration(secondsFromFrames(segment.endFrame - segment.startFrame))}</div>
                </div>
                <div className="relative mt-2">
                  <textarea
                    ref={(node) => { segmentPromptRefs.current[segment.id] = node; }}
                    value={segment.prompt}
                    onChange={(event) => handleSegmentPromptChange(index, event)}
                    onFocus={() => setActiveSegment(index)}
                    rows={3}
                    placeholder="填写这一段要生成的画面、动作、镜头和声音要求；输入 @ 可选择素材缩略图"
                    className="w-full resize-y rounded-lg border border-[#eadfce] bg-white p-2 text-xs leading-5 outline-none focus:border-yellow-400"
                  />
                  <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
                    <div className="rounded-lg border border-yellow-200 bg-yellow-50 px-3 py-2 text-[11px] font-bold leading-5 text-[#8f7b66]">输入 @ 后点击缩略图即可插入素材；也可以直接写 @图像1、@视频1、@音频1，系统会按固定编号识别。</div>
                    <button type="button" onClick={() => setAssetPickerSegmentId(assetPickerSegmentId === segment.id ? '' : segment.id)} className="rounded-lg border border-yellow-200 bg-white px-3 py-2 text-[11px] font-black text-[#8a5a00] hover:bg-yellow-50">选择@素材</button>
                  </div>
                  {assetPickerSegmentId === segment.id && (
                    <div className="absolute left-0 right-0 z-30 mt-2 rounded-2xl border border-yellow-200 bg-white p-3 shadow-xl">
                      <div className="mb-2 flex items-center justify-between gap-2">
                        <span className="text-xs font-black text-[#4b3d2f]">@素材缩略图选择</span>
                        <button type="button" onClick={() => setAssetPickerSegmentId('')} className="rounded-full bg-[#f8f3eb] p-1 text-[#8f7b66]"><X size={13} /></button>
                      </div>
                      <div className="grid max-h-64 gap-2 overflow-y-auto sm:grid-cols-3">
                        {images.map((asset) => (
                          <button key={`pick-image-${asset.id}`} type="button" onClick={() => insertMaterialToken(index, `@图像${asset.slot}`)} className="flex min-h-24 flex-col items-center justify-center gap-1.5 rounded-xl border border-yellow-200 bg-yellow-50 px-2 py-2 text-center text-[11px] font-black text-[#704a00] hover:bg-yellow-100">
                            <span className="flex h-14 w-full items-center justify-center overflow-hidden rounded-lg bg-[#eadfce]"><img src={asset.previewUrl} alt="" className="h-full w-full object-cover" /></span>
                            <span>@图像{asset.slot}</span>
                          </button>
                        ))}
                        {videos.map((asset) => (
                          <button key={`pick-video-${asset.id}`} type="button" onClick={() => insertMaterialToken(index, `@视频${asset.slot}`)} className="flex min-h-24 flex-col items-center justify-center gap-1.5 rounded-xl border border-blue-200 bg-blue-50 px-2 py-2 text-center text-[11px] font-black text-blue-700 hover:bg-blue-100">
                            <span className="flex h-14 w-full items-center justify-center overflow-hidden rounded-lg bg-black"><video src={asset.previewUrl} muted playsInline preload="metadata" className="h-full w-full object-cover" /></span>
                            <span>@视频{asset.slot}</span>
                          </button>
                        ))}
                        {audios.map((asset) => (
                          <button key={`pick-audio-${asset.id}`} type="button" onClick={() => insertMaterialToken(index, `@音频${asset.slot}`)} className="flex min-h-24 flex-col items-center justify-center gap-1.5 rounded-xl border border-emerald-200 bg-emerald-50 px-2 py-2 text-center text-[11px] font-black text-emerald-700 hover:bg-emerald-100">
                            <span className="flex h-14 w-full items-center justify-center rounded-lg bg-emerald-100"><Music size={22} /></span>
                            <span>@音频{asset.slot}</span>
                          </button>
                        ))}
                      </div>
                      {[images.length, videos.length, audios.length].every((count) => count === 0) && <p className="rounded-xl bg-[#fffaf2] p-3 text-center text-xs text-[#8f7b66]">请先在素材库上传图像、视频或音频。</p>}
                    </div>
                  )}
                </div>
                <LocalH3OptimizerButton
                  page="short_drama"
                  prompt={segment.prompt}
                  onChange={(value) => updateSegmentPrompt(index, value)}
                  duration={Math.max(1, secondsFromFrames(segment.endFrame - segment.startFrame))}
                  aspectRatio={`${width}:${height}`}
                  longestSide={Math.max(width, height)}
                  images={segmentImageFiles(segment)}
                  videos={segmentVideoFiles(segment)}
                  audios={segmentAudioFiles(segment)}
                  segmentIndex={index + 1}
                  totalSegments={segments.length}
                  workbenchMode="short_drama"
                  disabled={busy}
                  onBusyChange={setLocalOptimizerBusy}
                />
                <button
                  type="button"
                  onClick={() => void submit(index)}
                  disabled={busy || !taskIds[0]}
                  className={`mt-3 inline-flex w-full items-center justify-center gap-1 rounded-lg border px-3 py-2 text-[11px] font-black transition ${
                    busy || !taskIds[0]
                      ? 'cursor-not-allowed border-[#eadfce] bg-[#f5eee4] text-[#b9a995]'
                      : 'border-orange-200 bg-orange-50 text-orange-700 hover:border-orange-300 hover:bg-orange-100'
                  }`}
                  title={!taskIds[0] ? '完成一次生成后才能增量重生成' : '只重新生成本段及后续分段，并保留前面的结果'}
                >
                  <RotateCcw size={13} />重新生成本段及后续
                </button>
              </div>
            ))}
            <button type="button" onClick={addSegment} className="flex min-h-[220px] items-center justify-center gap-1 rounded-xl border border-dashed border-[#d9c8ae] bg-white px-3 py-2 text-xs font-black text-[#7a6856] transition hover:border-yellow-400 hover:bg-yellow-50"><Plus size={16} />新增分段</button>
          </div>

          <div className="mt-5 rounded-xl border border-[#eadfce] bg-white p-3 shadow-sm">
            <StepTitle step={3}>输出参数与生成（建议默认，高手可以自己改动）</StepTitle>
            <button type="button" onClick={() => void submit()} disabled={busy} className={`flex w-full items-center justify-center gap-2 rounded-xl px-5 py-4 text-sm font-black ${busy ? 'bg-[#d8cbb8] text-white' : 'breath-lamp-amber bg-gradient-to-r from-yellow-400 to-orange-300 text-[#3f3125]'}`}>{busy ? <Loader2 size={18} className="animate-spin" /> : <Play size={18} />}{busy ? '正在加入队列...' : '加入队列生成短剧'}</button>
            {status === 'error' && <div className="mt-3 rounded-xl bg-red-50 p-3 text-xs font-bold text-red-700"><AlertCircle size={14} className="mr-1 inline" />{statusText}</div>}
            {status === 'completed' && <div className="mt-3 rounded-xl bg-emerald-50 p-3 text-xs font-bold text-emerald-700"><CheckCircle2 size={14} className="mr-1 inline" />{statusText}</div>}
            {status === 'pending' && <div className="mt-3 rounded-xl bg-yellow-50 p-2"><div className="mb-1 flex items-center justify-between text-[10px] font-bold text-[#8f7b66]"><span>{statusText}</span><span>{progress}%</span></div><div className="h-1.5 overflow-hidden rounded-full bg-[#eadfce]"><div className="h-full rounded-full bg-gradient-to-r from-yellow-400 to-orange-300 transition-all" style={{ width: `${progress}%` }} /></div></div>}
          <div className="mt-2 rounded-xl border border-[#eadfce] bg-[#fffaf2]">
            <button
              type="button"
              onClick={() => setShowOutputParams((value) => !value)}
              className="flex w-full items-center justify-between gap-3 rounded-xl px-4 py-3 text-left transition hover:bg-white"
            >
              <span className="text-xs font-black text-[#7a6856]">参数设置（默认折叠）</span>
              {showOutputParams ? <ChevronUp size={17} className="text-[#c48a00]" /> : <ChevronDown size={17} className="text-[#c48a00]" />}
            </button>
            {showOutputParams && <div className="border-t border-[#eadfce] p-3">
            <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
              <label className="text-xs font-bold text-[#6e6155]">宽度<input type="number" min="32" step="32" value={width} onChange={(event) => setWidth(Number(event.target.value) || 32)} className="mt-1 w-full rounded border p-2 font-normal" /></label>
              <label className="text-xs font-bold text-[#6e6155]">高度<input type="number" min="32" step="32" value={height} onChange={(event) => setHeight(Number(event.target.value) || 32)} className="mt-1 w-full rounded border p-2 font-normal" /></label>
              <label className="text-xs font-bold text-[#6e6155]">Steps<input type="number" min="1" max="200" value={steps} onChange={(event) => setSteps(Number(event.target.value) || 8)} className="mt-1 w-full rounded border p-2 font-normal" /></label>
              <label className="text-xs font-bold text-[#6e6155]">Seed<input type="number" min="0" value={seed} onChange={(event) => setSeed(Number(event.target.value) || 0)} className="mt-1 w-full rounded border p-2 font-normal" /></label>
              <label className="text-xs font-bold text-[#6e6155]">Sampler<input value={sampler} onChange={(event) => setSampler(event.target.value)} className="mt-1 w-full rounded border p-2 font-normal" /></label>
              <label className="text-xs font-bold text-[#6e6155]">Scheduler<input value={scheduler} onChange={(event) => setScheduler(event.target.value)} className="mt-1 w-full rounded border p-2 font-normal" /></label>
              <label className="flex items-center gap-2 rounded-xl bg-white p-2 text-xs font-bold text-[#6e6155]"><input type="checkbox" checked={secondPass} onChange={(event) => setSecondPass(event.target.checked)} />启用二阶段采样</label>
              <label className="text-xs font-bold text-[#6e6155]">二阶段采样步数<input type="number" min="1" max="20" value={secondPassHighSteps} onChange={(event) => setSecondPassHighSteps(Number(event.target.value) || 2)} className="mt-1 w-full rounded border p-2 font-normal" /></label>
              <label className="flex items-center gap-2 rounded-xl bg-white p-2 text-xs font-bold text-[#6e6155]"><input type="checkbox" checked={continueAudioLatent} onChange={(event) => setContinueAudioLatent(event.target.checked)} />延续音频连续性</label>
              <label className="text-xs font-bold text-[#6e6155]">参考图尺寸<select value={refImageSize} onChange={(event) => setRefImageSize(event.target.value)} className="mt-1 w-full rounded border p-2 font-normal"><option value="match">match</option><option value="max">max</option></select></label>
            </div>
            <p className="mt-3 text-[11px] leading-4 text-[#8f7b66]">宽高会按工作流直接提交；分段会按照时间线连续生成。二阶段采样和高参考尺寸会增加显存占用。</p>
            </div>}
          </div>
          </div>

          <StepTitle step={4}>结果预览</StepTitle>
          <div className="rounded-xl border border-[#eadfce] bg-white p-3">
            <PreviewToolbar videoUrl={videoUrl} onRegenerate={() => void submit()} onClear={() => { setVideoUrl(''); setVideoCurrentTime(0); }} />
            <div className="mt-2 flex min-h-[360px] items-center justify-center overflow-hidden rounded-xl bg-[#1a1a1a]">
              {videoUrl ? (
                <video
                  key={videoUrl}
                  ref={videoRef}
                  src={videoUrl}
                  controls
                  autoPlay
                  playsInline
                  onLoadedMetadata={(event) => setVideoDuration(event.currentTarget.duration || generationSeconds)}
                  onTimeUpdate={(event) => setVideoCurrentTime(event.currentTarget.currentTime)}
                  className="h-full max-h-[620px] w-full object-contain"
                />
              ) : <div className="px-4 text-center text-sm leading-6 text-[#c9bba8]">节点 10 完成后，短剧视频会自动播放。</div>}
            </div>
            {videoUrl && segmentRanges.length > 0 && (
              <div className="mt-3 rounded-xl border border-[#eadfce] bg-[#fffaf2] p-3">
                <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-[11px] font-bold text-[#8f7b66]">
                  <span>分段预览 · 当前第 {activePlaybackSegment + 1} 段</span>
                  <span>{formatDuration(videoCurrentTime)} / {formatDuration(videoDuration || generationSeconds)}</span>
                </div>
                <div className="flex h-9 w-full gap-1 overflow-hidden rounded-lg bg-[#eadfce] p-1">
                  {segmentRanges.map((range) => {
                    const isActive = activePlaybackSegment === range.index;
                    const colors = ['#f6c453', '#8cc8ff', '#c6a7f2', '#8ed8ba', '#ffaaa0', '#f4a6d7'];
                    return (
                      <button
                        type="button"
                        key={segments[range.index]?.id || range.index}
                        onClick={() => {
                          if (!videoRef.current) return;
                          videoRef.current.currentTime = range.start;
                          setVideoCurrentTime(range.start);
                          setActiveSegment(range.index);
                        }}
                        style={{ flexGrow: range.effectiveDuration, backgroundColor: colors[range.index % colors.length] }}
                        className={`relative min-w-[34px] overflow-hidden rounded-md px-1 text-[10px] font-black text-[#3f3125] transition ${isActive ? 'ring-2 ring-white ring-offset-1 ring-offset-[#fffaf2] brightness-105' : 'opacity-75 hover:opacity-100'}`}
                        title={`第${range.index + 1}段 · ${formatDuration(range.start)}～${formatDuration(range.end)} · 有效 ${formatDuration(range.effectiveDuration)}${range.overlap ? ` · 重叠 ${formatDuration(range.overlap)}` : ''}`}
                      >
                        第{range.index + 1}段
                      </button>
                    );
                  })}
                </div>
                <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[10px] text-[#a18a73]">
                  {segmentRanges.map((range) => <span key={`label-${segments[range.index]?.id || range.index}`}>第{range.index + 1}段 {formatDuration(range.effectiveDuration)}{range.overlap ? `（重叠 ${formatDuration(range.overlap)}）` : ''}</span>)}
                </div>
              </div>
            )}
          </div>

          <StepTitle step={5}>任务队列与历史记录</StepTitle>
          <div className="min-h-[460px] rounded-xl border border-[#eadfce] bg-white p-3"><TaskQueuePanel onPreviewVideo={preview} autoPreviewTaskIds={taskIds} className="min-h-[420px]" /></div>
        </section>
      </div>
    </main>
  );
};

export default ShortDramaWorkbenchPage;

