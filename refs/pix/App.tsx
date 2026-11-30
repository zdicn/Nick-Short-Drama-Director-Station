import { useEffect } from 'react';
import { useDraftsReady, usePersistentState } from './components/draftPersistence';
import Sidebar from './components/Sidebar';
import DigitalHumanPage from './components/DigitalHumanPage';
import InfiniteDigitalHumanPage from './components/InfiniteDigitalHumanPage';
import DigitalHumanMvPage from './components/DigitalHumanMvPage';
import ShortCommercePage from './components/ShortCommercePage';
import StudioIntro from './components/StudioIntro';
import HelpCenter from './components/HelpCenter';

import ImageWorkspacePage from './components/ImageWorkspacePage';
import TextToVideoPage from './components/TextToVideoPage';
import ImageToVideoPage from './components/ImageToVideoPage';
import StartEndVideoPage from './components/StartEndVideoPage';
import ReferenceVideoPage from './components/ReferenceVideoPage';
import SinglePassReferenceVideoPage from './components/SinglePassReferenceVideoPage';
import ReferenceVideoNewPage from './components/ReferenceVideoNewPage';
import AdvancedReferenceVideoPage from './components/AdvancedReferenceVideoPage';
import WuxiReferenceVideoPage from './components/WuxiReferenceVideoPage';
import DirectorPage from './components/DirectorPage';
import AudioDrivenDirectorPage from './components/AudioDrivenDirectorPage';
import MotionTransferPage from './components/MotionTransferPage';
import RoleReplacementPage from './components/RoleReplacementPage';
import MinimaxVideoEditPage from './components/MinimaxVideoEditPage';
import FaceSwapPage from './components/FaceSwapPage';
import PromptTutorial from './components/PromptTutorial';
import IntegratedVideoPage from './components/IntegratedVideoPage';
import VideoRecreatorPage from './components/VideoRecreatorPage';
import VideoDownloaderPage from './components/VideoDownloaderPage';
import ImageUpscalePage from './components/ImageUpscalePage';
import VideoUpscalePage from './components/VideoUpscalePage';
import ShortDramaWorkbenchPage from './components/ShortDramaWorkbenchPage';
import CharacterThreeViewPage from './components/CharacterThreeViewPage';
import CharacterFourViewPage from './components/CharacterFourViewPage';
import MinuteLongVideoWorkbenchPage from './components/MinuteLongVideoWorkbenchPage';
import OpenSourceImagePage from './components/OpenSourceImagePage';
import AudioClonePage from './components/AudioClonePage';
import ToonflowPage from './components/ToonflowPage';
import ShortDramaFactoryPage from './components/ShortDramaFactoryPage';
import PoseCostumePage from './components/PoseCostumePage';
import PoseEditorPage from './components/PoseEditorPage';
import DualPoseEditorPage from './components/DualPoseEditorPage';

function App() {
  const draftsReady = useDraftsReady();
  const [activeTab, setActiveTab] = usePersistentState('app:active-tab', 'director-r2v');

  useEffect(() => {
    const handleOpenDirector = (event: Event) => {
      const tab = (event as CustomEvent<string>).detail;
      if (tab) setActiveTab(tab);
    };
    window.addEventListener('pix-open-tab', handleOpenDirector);
    return () => window.removeEventListener('pix-open-tab', handleOpenDirector);
  }, []);

  if (!draftsReady) {
    return <div className="flex h-screen items-center justify-center bg-[#f8f3eb] text-sm font-bold text-[#8f7b66]">正在恢复本地草稿…</div>;
  }

  return (
    <div className="flex h-screen overflow-hidden font-sans text-gray-800">
      <Sidebar activeTab={activeTab} onTabChange={setActiveTab} />

      
      {/* Keep inactive pages mounted by toggling CSS display. */}
      <div className={`flex-1 ${(activeTab === 'editor') ? 'block' : 'hidden'}`}>
        <DigitalHumanPage />
      </div>

      <div className={`flex-1 ${activeTab === 'infinite-digital-human' ? 'block' : 'hidden'}`}>
        <InfiniteDigitalHumanPage />
      </div>

      <div className={`flex-1 ${activeTab === 'digital-human-mv' ? 'block' : 'hidden'}`}>
        <DigitalHumanMvPage />
      </div>


      <div className={`flex-1 ${activeTab === 'short-commerce' ? 'block' : 'hidden'}`}>
        <ShortCommercePage />
      </div>
      
      <div className={`flex-1 ${activeTab === 'text-video' ? 'block' : 'hidden'}`}>
        <TextToVideoPage />
      </div>
      
      <div className={`flex-1 ${activeTab === 'image-video' ? 'block' : 'hidden'}`}>
        <ImageToVideoPage />
      </div>
      
      <div className={`flex-1 ${activeTab === 'start-end-video' ? 'block' : 'hidden'}`}>
        <StartEndVideoPage />
      </div>
      
      <div className={`flex-1 ${activeTab === 'reference-video' ? 'block' : 'hidden'}`}>
        <ReferenceVideoPage />
      </div>

      <div className={`flex-1 ${activeTab === 'single-reference-video' ? 'block' : 'hidden'}`}>
        <SinglePassReferenceVideoPage />
      </div>

      <div className={`flex-1 ${activeTab === 'reference-video-new' ? 'block' : 'hidden'}`}>
        <ReferenceVideoNewPage />
      </div>

      <div className={`flex-1 ${activeTab === 'advanced-reference-video' ? 'block' : 'hidden'}`}>
        <AdvancedReferenceVideoPage />
      </div>

      <div className={`flex-1 ${activeTab === 'wuxi-reference-video' ? 'block' : 'hidden'}`}>
        <WuxiReferenceVideoPage />
      </div>

      <div className={`min-w-0 flex-1 ${activeTab === 'director-r2v' ? 'block' : 'hidden'}`}>
        <DirectorPage />
      </div>

      <div className={`flex-1 ${activeTab === 'short-drama-workbench' ? 'block' : 'hidden'}`}>
        <ShortDramaWorkbenchPage />
      </div>

      <div className={`flex-1 ${activeTab === 'toonflow' ? 'block' : 'hidden'}`}>
        <ToonflowPage isActive={activeTab === 'toonflow'} onOpenDirector={() => setActiveTab('director-r2v')} onOpenShortDrama={() => setActiveTab('short-drama-workbench')} />
      </div>

      <div className={`flex-1 ${activeTab === 'drama-factory' ? 'block' : 'hidden'}`}>
        <ShortDramaFactoryPage isActive={activeTab === 'drama-factory'} />
      </div>

      <div className={`flex-1 min-w-0 ${activeTab === 'pose-costume' ? 'block' : 'hidden'}`}>
        <PoseCostumePage isActive={activeTab === 'pose-costume'} />
      </div>

      <div className={`flex-1 ${activeTab === 'minute-long-video-workbench' ? 'block' : 'hidden'}`}>
        <MinuteLongVideoWorkbenchPage />
      </div>

      <div className={`flex-1 ${activeTab === 'integrated-video' ? 'block' : 'hidden'}`}>
        <IntegratedVideoPage />
      </div>

      <div className={`flex-1 ${activeTab === 'video-recreator' ? 'block' : 'hidden'}`}>
        <VideoRecreatorPage />
      </div>

      <div className={`flex-1 ${activeTab === 'video-download' ? 'block' : 'hidden'}`}>
        <VideoDownloaderPage isActive={activeTab === 'video-download'} />
      </div>

      <div className={`flex-1 ${activeTab === 'audio-driven-director' ? 'block' : 'hidden'}`}>
        <AudioDrivenDirectorPage />
      </div>

      <div className={`flex-1 ${activeTab === 'motion-transfer' ? 'block' : 'hidden'}`}>
        <MotionTransferPage />
      </div>

      <div className={`flex-1 ${activeTab === 'role-replacement' ? 'block' : 'hidden'}`}>
        <RoleReplacementPage />
      </div>

      <div className={`flex-1 ${activeTab === 'minimax-video-edit' ? 'block' : 'hidden'}`}>
        <MinimaxVideoEditPage />
      </div>

      <div className={`flex-1 ${activeTab === 'face-swap' ? 'block' : 'hidden'}`}>
        <FaceSwapPage />
      </div>

      <div className={`flex-1 ${activeTab === 'image-upscale' ? 'block' : 'hidden'}`}>
        <ImageUpscalePage />
      </div>

      <div className={`flex-1 ${activeTab === 'pose-editor' ? 'block' : 'hidden'}`}>
        <PoseEditorPage />
      </div>

      <div className={`flex-1 ${activeTab === 'pose-editor-dual' ? 'block' : 'hidden'}`}>
        <DualPoseEditorPage />
      </div>

      <div className={`flex-1 ${activeTab === 'character-three-view' ? 'block' : 'hidden'}`}>
        <CharacterThreeViewPage />
      </div>

      <div className={`flex-1 ${activeTab === 'character-four-view' ? 'block' : 'hidden'}`}>
        <CharacterFourViewPage />
      </div>

      <div className={`flex-1 ${activeTab === 'video-upscale' ? 'block' : 'hidden'}`}>
        <VideoUpscalePage />
      </div>

      <div className={`flex-1 ${activeTab === 'open-source-image' ? 'block' : 'hidden'}`}>
        <OpenSourceImagePage />
      </div>
      <div className={`min-w-0 flex-1 ${activeTab === 'audio-clone' ? 'block' : 'hidden'}`}>
        <AudioClonePage />
      </div>
      
      <div className={`flex-1 ${activeTab === 'prompt-tutorial' ? 'block' : 'hidden'}`}>
        <PromptTutorial />
      </div>
      
      <div className={`flex-1 ${activeTab === 'about' ? 'block' : 'hidden'}`}>
        <StudioIntro />
      </div>
      
      <div className={`flex-1 ${activeTab === 'help' ? 'block' : 'hidden'}`}>
        <HelpCenter />
      </div>

      <div className={`flex-1 ${(activeTab === 'settings') ? 'block' : 'hidden'}`}>
        <ImageWorkspacePage />
      </div>
    </div>
  );
}

export default App;




