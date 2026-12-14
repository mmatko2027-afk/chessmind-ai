import { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import { Chess, type Square } from 'chess.js';
import {
  buildChessPieceGroup,
  createPieceMaterials,
  createSharedPieceGeometries,
  disposePieceMaterials,
  disposeSharedPieceGeometries,
  type PieceColor,
  type PieceType,
} from './pieceFactory';
import { attachBoardInteraction } from './useBoardInteraction';
import type { SelectedPieceInfo } from '../../utils/pieceGuides';
import {
  FILES,
  squareToWorld,
} from './boardGeometry';

import {
  createBoardSceneSetup,
  type CameraPreset,
  getCameraPresetPosition,
} from './boardSceneSetup';
import { BoardOverlayHUD } from './BoardOverlayHUD';
interface ChessBoard3DProps {
  gameId?: string;
  fen: string;
  currentTurn: 'white' | 'black';
  playerColor: 'white' | 'black';
  opponent: 'stockfish' | 'maia' | 'human';
  starterNote?: string;
  isCheck: boolean;
  lastMove: { from: string; to: string } | null;
  hintMove?: { from: string; to: string } | null;
  disabled?: boolean;
  zenMode: boolean;
  onToggleZenMode: () => void;
  onAttemptMove: (from: string, to: string, promotion?: string) => Promise<void>;
  onSelectPiece?: (info: SelectedPieceInfo | null) => void;
  capturedWhite: string[];
  capturedBlack: string[];
  status: string;
}

const _targetCamPos = new THREE.Vector3();
const _targetLookAt = new THREE.Vector3(0, 0, 0);

export function ChessBoard3D({
  gameId,
  fen,
  currentTurn,
  playerColor,
  opponent,
  starterNote,
  isCheck,
  lastMove,
  hintMove = null,
  disabled = false,
  zenMode,
  onToggleZenMode,
  onAttemptMove,
  onSelectPiece,
  capturedWhite,
  capturedBlack,
  status,
}: ChessBoard3DProps) {
  const mountRef = useRef<HTMLDivElement | null>(null);
  const [selectedSquare, setSelectedSquare] = useState<string | null>(null);
  const [legalTargets, setLegalTargets] = useState<string[]>([]);
  const [captureTargets, setCaptureTargets] = useState<string[]>([]);
  const [promotionPending, setPromotionPending] = useState<{ from: string; to: string } | null>(null);
  const [cameraPreset, setCameraPreset] = useState<CameraPreset>('white');
  const [autoFlip, setAutoFlip] = useState<boolean>(false);
  const [controlsCollapsed, setControlsCollapsed] = useState<boolean>(false);
  const [webglError, setWebglError] = useState<string | null>(null);

  // Refs to share live React props with Three.js event/render loop without rebuilding scene
  const fenRef = useRef(fen);
  const playerColorRef = useRef(playerColor);
  const opponentRef = useRef(opponent);
  const lastMoveRef = useRef(lastMove);
  const hintMoveRef = useRef(hintMove);
  const selectedRef = useRef<string | null>(null);
  const disabledRef = useRef(disabled);
  const onAttemptMoveRef = useRef(onAttemptMove);
  const onSelectPieceRef = useRef(onSelectPiece);
  const requestRenderRef = useRef<() => void>(() => {});
  const cameraAnimatingRef = useRef(false);
  const presetTargetRef = useRef<THREE.Vector3>(new THREE.Vector3(0, 6.8, 7.6));
  const pieceAnimMapRef = useRef<
    Map<
      string,
      {
        group: THREE.Group;
        targetX: number;
        targetZ: number;
        color: PieceColor;
        type: PieceType;
      }
    >
  >(new Map());
  const syncBoardRef = useRef<() => void>(() => {});
  const updateHighlightsRef = useRef<() => void>(() => {});

  fenRef.current = fen;
  playerColorRef.current = playerColor;
  opponentRef.current = opponent;
  lastMoveRef.current = lastMove;
  hintMoveRef.current = hintMove;
  disabledRef.current = disabled;
  onAttemptMoveRef.current = onAttemptMove;
  onSelectPieceRef.current = onSelectPiece;

  // Orient camera to player's assigned color when a new game starts
  useEffect(() => {
    const nextPreset: CameraPreset = playerColor === 'black' ? 'black' : 'white';
    setCameraPreset(nextPreset);
    presetTargetRef.current.copy(getCameraPresetPosition(nextPreset));
    cameraAnimatingRef.current = true;
    requestRenderRef.current();
  }, [gameId, playerColor]);

  // Auto-flip camera when turn changes if enabled
  useEffect(() => {
    if (!autoFlip) return;
    const nextPreset: CameraPreset = currentTurn === 'white' ? 'white' : 'black';
    setCameraPreset(nextPreset);
    presetTargetRef.current.copy(getCameraPresetPosition(nextPreset));
    cameraAnimatingRef.current = true;
    requestRenderRef.current();
  }, [currentTurn, autoFlip]);

  // Keyboard shortcut 'H' for Zen mode
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (
        e.key.toLowerCase() === 'h' &&
        document.activeElement?.tagName !== 'INPUT' &&
        document.activeElement?.tagName !== 'TEXTAREA'
      ) {
        onToggleZenMode();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [onToggleZenMode]);

  // Clear selection when FEN changes
  useEffect(() => {
    selectedRef.current = null;
    setSelectedSquare(null);
    setLegalTargets([]);
    setCaptureTargets([]);
    onSelectPieceRef.current?.(null);
    syncBoardRef.current();
    updateHighlightsRef.current();
    requestRenderRef.current();
  }, [fen, lastMove, isCheck]);

  // Update highlights whenever selectedSquare or hintMove changes
  useEffect(() => {
    selectedRef.current = selectedSquare;
    updateHighlightsRef.current();
    requestRenderRef.current();
  }, [selectedSquare, legalTargets, captureTargets, hintMove]);

  useEffect(() => {
    const container = mountRef.current;
    if (!container) return;

    // Software WebGL guard (SwiftShader/llvmpipe/WARP)
    const isSoftwareGl = (() => {
      const probe = document.createElement('canvas').getContext('webgl2');
      if (!probe) return true;
      const ext = probe.getExtension('WEBGL_debug_renderer_info');
      const param = ext ? ext.UNMASKED_RENDERER_WEBGL : probe.RENDERER;
      const gpu = String(probe.getParameter(param));
      probe.getExtension('WEBGL_lose_context')?.loseContext();
      return /SwiftShader|llvmpipe|softpipe|Software|Basic Render/i.test(gpu);
    })();

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({
        antialias: !isSoftwareGl,
        powerPreference: 'high-performance',
      });
    } catch {
      setWebglError('WebGL недоступний у поточному браузері.');
      return;
    }

    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.08;
    renderer.setPixelRatio(isSoftwareGl ? 1 : Math.min(window.devicePixelRatio, 2));
    renderer.shadowMap.enabled = !isSoftwareGl;
    renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    renderer.setSize(container.clientWidth, container.clientHeight, false);
    renderer.domElement.style.width = '100%';
    renderer.domElement.style.height = '100%';
    renderer.domElement.style.display = 'block';
    container.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    scene.background = new THREE.Color('#0B0E14');
    scene.fog = new THREE.FogExp2('#0B0E14', 0.022);

    const camera = new THREE.PerspectiveCamera(
      40,
      container.clientWidth / Math.max(container.clientHeight, 1),
      0.1,
      100,
    );
    camera.position.copy(presetTargetRef.current);

    // Procedural Studio Environment Map
    const pmremGenerator = new THREE.PMREMGenerator(renderer);
    const envTexture = pmremGenerator.fromScene(new RoomEnvironment(), 0.04).texture;
    scene.environment = envTexture;
    pmremGenerator.dispose();
    const {
      squareHitMeshes,
      overlayMeshes,
      studioGroundGeo,
      studioGroundMat,
      frameGeo,
      frameMat,
      frameTex,
      lightSqTex,
      darkSqTex,
      squareGeo,
      lightMat,
      darkMat,
      overlayPlaneGeo,
      dotGeo,
      ringGeo,
      selectedOverlayMat,
      lastMoveOverlayMat,
      checkOverlayMat,
      hintOverlayMat,
      legalDotMat,
      captureRingMat,
    } = createBoardSceneSetup(scene, renderer);

    
    // Pieces Group & Shared Geometries/Materials
    const piecesRoot = new THREE.Group();
    scene.add(piecesRoot);
    const sharedGeos = createSharedPieceGeometries();
    const pieceMats = createPieceMaterials();

    // Sync 3D piece meshes to current FEN
    const syncBoardToFen = () => {
      const chess = new Chess(fenRef.current);
      const board = chess.board();
      const desiredSquares = new Map<string, { type: PieceType; color: PieceColor }>();

      for (let r = 0; r < 8; r++) {
        for (let c = 0; c < 8; c++) {
          const cell = board[r][c];
          if (cell) {
            const sq = `${FILES[c]}${8 - r}`;
            desiredSquares.set(sq, { type: cell.type, color: cell.color });
          }
        }
      }

      // Clear and rebuild pieces cleanly when board changes, keeping smooth hop-in for moved piece
      const existingByKey = new Map<string, typeof pieceAnimMapRef.current extends Map<string, infer V> ? V[] : never>();
      for (const entry of pieceAnimMapRef.current.values()) {
        const key = `${entry.color}_${entry.type}`;
        const list = existingByKey.get(key) ?? [];
        list.push(entry);
        existingByKey.set(key, list);
      }

      const nextMap = new Map<
        string,
        {
          group: THREE.Group;
          targetX: number;
          targetZ: number;
          color: PieceColor;
          type: PieceType;
        }
      >();

      // First pass: keep pieces still on the same square
      for (const [sq, info] of desiredSquares.entries()) {
        const existing = pieceAnimMapRef.current.get(sq);
        if (existing && existing.color === info.color && existing.type === info.type) {
          const [tx, tz] = squareToWorld(sq);
          existing.targetX = tx;
          existing.targetZ = tz;
          nextMap.set(sq, existing);
          // Remove from pool
          const key = `${info.color}_${info.type}`;
          const pool = existingByKey.get(key);
          if (pool) {
            const idx = pool.indexOf(existing);
            if (idx >= 0) pool.splice(idx, 1);
          }
        }
      }

      // Second pass: reuse moved pieces of same color+type or instantiate new ones
      for (const [sq, info] of desiredSquares.entries()) {
        if (nextMap.has(sq)) continue;
        const [tx, tz] = squareToWorld(sq);
        const key = `${info.color}_${info.type}`;
        const pool = existingByKey.get(key);
        const reused = pool?.shift();

        if (reused) {
          reused.targetX = tx;
          reused.targetZ = tz;
          reused.group.userData.square = sq;
          nextMap.set(sq, reused);
        } else {
          const group = buildChessPieceGroup(info.type, info.color, sharedGeos, pieceMats);
          group.position.set(tx, 0, tz);
          group.userData.square = sq;
          piecesRoot.add(group);
          nextMap.set(sq, {
            group,
            targetX: tx,
            targetZ: tz,
            color: info.color,
            type: info.type,
          });
        }
      }

      // Remove captured/unused pieces from scene
      for (const pool of existingByKey.values()) {
        for (const leftover of pool) {
          piecesRoot.remove(leftover.group);
        }
      }

      pieceAnimMapRef.current = nextMap;
    };

    syncBoardRef.current = syncBoardToFen;
    syncBoardToFen();

    const updateHighlights = () => {
      const chess = new Chess(fenRef.current);
      const sel = selectedRef.current;

      let legalSet = new Set<string>();
      let captureSet = new Set<string>();
      if (sel) {
        const moves = chess.moves({ square: sel as Square, verbose: true });
        for (const m of moves) {
          if (m.captured) captureSet.add(m.to);
          else legalSet.add(m.to);
        }
      }

      // Find checked king square
      let checkKingSq: string | null = null;
      if (chess.isCheck()) {
        const board = chess.board();
        const turnColor = chess.turn();
        for (let r = 0; r < 8; r++) {
          for (let c = 0; c < 8; c++) {
            const cell = board[r][c];
            if (cell && cell.type === 'k' && cell.color === turnColor) {
              checkKingSq = `${FILES[c]}${8 - r}`;
            }
          }
        }
      }

      const curLastMove = lastMoveRef.current;
      const curHintMove = hintMoveRef.current;

      for (const [sq, nodes] of overlayMeshes.entries()) {
        nodes.dot.visible = legalSet.has(sq);
        nodes.ring.visible = captureSet.has(sq);

        if (checkKingSq === sq) {
          nodes.plane.material = checkOverlayMat;
          nodes.plane.visible = true;
        } else if (sel === sq) {
          nodes.plane.material = selectedOverlayMat;
          nodes.plane.visible = true;
        } else if (curHintMove && (curHintMove.from === sq || curHintMove.to === sq)) {
          nodes.plane.material = hintOverlayMat;
          nodes.plane.visible = true;
        } else if (curLastMove && (curLastMove.from === sq || curLastMove.to === sq)) {
          nodes.plane.material = lastMoveOverlayMat;
          nodes.plane.visible = true;
        } else {
          nodes.plane.visible = false;
        }
      }
    };

    updateHighlightsRef.current = updateHighlights;
    updateHighlights();

    // OrbitControls
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = !isSoftwareGl;
    controls.dampingFactor = 0.08;
    controls.minDistance = 5.5;
    controls.maxDistance = 18;
    controls.maxPolarAngle = Math.PI / 2.15;
    controls.target.set(0, 0, 0);

    controls.addEventListener('start', () => {
      cameraAnimatingRef.current = false;
    });
    controls.addEventListener('change', () => {
      requestRenderRef.current();
    });

    const detachBoardInteraction = attachBoardInteraction({
      canvas: renderer.domElement,
      camera,
      squareHitMeshes,
      getFen: () => fenRef.current,
      getSelectedSquare: () => selectedRef.current,
      isDisabled: () => disabledRef.current,
      getPlayerColor: () => playerColorRef.current,
      getOpponent: () => opponentRef.current,
      setSelectedSquare,
      setLegalTargets,
      setCaptureTargets,
      setPromotionPending,
      onAttemptMove: (from, to) => onAttemptMoveRef.current(from, to),
      onSelectPiece: (info) => onSelectPieceRef.current?.(info),
    });

    // Context Loss Handling
    const onContextLost = (e: Event) => {
      e.preventDefault();
      setWebglError('Втрачено контекст WebGL. Відновлення...');
    };
    const onContextRestored = () => {
      setWebglError(null);
      requestRenderRef.current();
    };
    renderer.domElement.addEventListener('webglcontextlost', onContextLost);
    renderer.domElement.addEventListener('webglcontextrestored', onContextRestored);

    if (!isSoftwareGl) {
      renderer.compile(scene, camera);
    }

    // On-demand render & smooth damping loop
    let frameId = 0;
    let renderBusy = false;
    let renderDirty = false;
    let lastTime = performance.now();

    function afterDraw(cb: () => void) {
      const gl = renderer.getContext() as WebGL2RenderingContext;
      const sync = gl.fenceSync(gl.SYNC_GPU_COMMANDS_COMPLETE, 0);
      gl.flush();
      const poll = () => {
        const state = sync && gl.getSyncParameter(sync, gl.SYNC_STATUS);
        if (state === gl.UNSIGNALED) {
          frameId = window.setTimeout(poll, 5);
        } else {
          if (sync) gl.deleteSync(sync);
          frameId = window.setTimeout(cb, 80);
        }
      };
      frameId = window.setTimeout(poll, 5);
    }

    function requestRender() {
      if (renderBusy) {
        renderDirty = true;
        return;
      }
      renderBusy = true;
      frameId = requestAnimationFrame((now) => {
        renderDirty = false;
        const delta = Math.min((now - lastTime) / 1000, 0.05);
        lastTime = now;

        let needsMoreFrames = false;

        // Smooth piece movement damping
        for (const entry of pieceAnimMapRef.current.values()) {
          const dx = entry.targetX - entry.group.position.x;
          const dz = entry.targetZ - entry.group.position.z;
          const dist = Math.hypot(dx, dz);
          if (dist > 0.004) {
            entry.group.position.x = THREE.MathUtils.damp(
              entry.group.position.x,
              entry.targetX,
              11,
              delta,
            );
            entry.group.position.z = THREE.MathUtils.damp(
              entry.group.position.z,
              entry.targetZ,
              11,
              delta,
            );
            // Graceful subtle hop while gliding
            entry.group.position.y = Math.min(dist * 0.25, 0.42);
            needsMoreFrames = true;
          } else {
            entry.group.position.x = entry.targetX;
            entry.group.position.z = entry.targetZ;
            entry.group.position.y = 0;
          }
        }

        // Smooth camera preset damping
        if (cameraAnimatingRef.current) {
          _targetCamPos.copy(presetTargetRef.current);
          camera.position.x = THREE.MathUtils.damp(camera.position.x, _targetCamPos.x, 7, delta);
          camera.position.y = THREE.MathUtils.damp(camera.position.y, _targetCamPos.y, 7, delta);
          camera.position.z = THREE.MathUtils.damp(camera.position.z, _targetCamPos.z, 7, delta);
          controls.target.lerp(_targetLookAt, 1 - Math.exp(-7 * delta));
          if (camera.position.distanceTo(_targetCamPos) < 0.04) {
            camera.position.copy(_targetCamPos);
            cameraAnimatingRef.current = false;
          } else {
            needsMoreFrames = true;
          }
        }

        const didControlsMove = controls.update();
        if (didControlsMove && !isSoftwareGl) {
          needsMoreFrames = true;
        }

        renderer.render(scene, camera);

        const done = () => {
          renderBusy = false;
          if (renderDirty || needsMoreFrames) {
            requestRender();
          }
        };

        if (isSoftwareGl) afterDraw(done);
        else done();
      });
    }

    requestRenderRef.current = requestRender;
    requestRender();

    const onResize = () => {
      if (!container) return;
      const w = Math.max(container.clientWidth, 1);
      const h = Math.max(container.clientHeight, 1);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      renderer.setSize(w, h, false);
      requestRender();
    };

    const resizeObserver = new ResizeObserver(onResize);
    resizeObserver.observe(container);

    return () => {
      cancelAnimationFrame(frameId);
      clearTimeout(frameId);
      resizeObserver.disconnect();
      detachBoardInteraction();
      renderer.domElement.removeEventListener('webglcontextlost', onContextLost);
      renderer.domElement.removeEventListener('webglcontextrestored', onContextRestored);
      controls.dispose();

      disposeSharedPieceGeometries(sharedGeos);
      disposePieceMaterials(pieceMats);
      studioGroundGeo.dispose();
      studioGroundMat.dispose();
      frameGeo.dispose();
      frameMat.dispose();
      frameTex.dispose();
      lightSqTex.dispose();
      darkSqTex.dispose();
      squareGeo.dispose();
      lightMat.dispose();
      darkMat.dispose();
      overlayPlaneGeo.dispose();
      dotGeo.dispose();
      ringGeo.dispose();
      selectedOverlayMat.dispose();
      lastMoveOverlayMat.dispose();
      checkOverlayMat.dispose();
      hintOverlayMat.dispose();
      legalDotMat.dispose();
      captureRingMat.dispose();
      envTexture.dispose();
      renderer.dispose();

      if (renderer.domElement.parentNode === container) {
        container.removeChild(renderer.domElement);
      }
    };
  }, []);

  const applyCameraPreset = (preset: CameraPreset) => {
    setCameraPreset(preset);
    presetTargetRef.current.copy(getCameraPresetPosition(preset));
    cameraAnimatingRef.current = true;
    requestRenderRef.current();
  };
return (
    <BoardOverlayHUD
      mountRef={mountRef}
      currentTurn={currentTurn}
      starterNote={starterNote ?? ''}
      isCheck={isCheck}
      selectedSquare={selectedSquare}
      legalTargets={legalTargets}
      captureTargets={captureTargets}
      capturedWhite={capturedWhite}
      capturedBlack={capturedBlack}
      webglError={webglError}
      promotionPending={promotionPending}
      status={status}
      setPromotionPending={setPromotionPending}
      onAttemptMove={onAttemptMove}
      controlsCollapsed={controlsCollapsed}
      setControlsCollapsed={setControlsCollapsed}
      cameraPreset={cameraPreset}
      applyCameraPreset={applyCameraPreset}
      setAutoFlip={setAutoFlip}
      autoFlip={autoFlip}
      onToggleZenMode={onToggleZenMode}
      zenMode={zenMode}
    />
  );

}