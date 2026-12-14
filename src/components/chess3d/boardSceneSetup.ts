import * as THREE from 'three';
import { FILES, SQUARE_SIZE, squareToWorld, createWoodSquareTexture, createBoardFrameTexture } from './boardGeometry';
export type CameraPreset = 'white' | 'black' | 'top' | 'iso';
export function getCameraPresetPosition(preset: CameraPreset): THREE.Vector3 {
  if (preset === 'white') return new THREE.Vector3(0, 6.8, 7.6);
  if (preset === 'black') return new THREE.Vector3(0, 6.8, -7.6);
  if (preset === 'top') return new THREE.Vector3(0, 11.2, 0.35);
  return new THREE.Vector3(6.2, 6.4, 6.4);
}
export function createBoardSceneSetup(
  scene: THREE.Scene,
  renderer: THREE.WebGLRenderer,
) {
const hemiLight = new THREE.HemisphereLight(0xdbeafe, 0x1e1b18, 0.75);
    scene.add(hemiLight);

    const keyLight = new THREE.DirectionalLight(0xfff1dc, 2.2);
    keyLight.position.set(6, 11, 6);
    keyLight.castShadow = true;
    keyLight.shadow.mapSize.set(1024, 1024);
    keyLight.shadow.camera.near = 1;
    keyLight.shadow.camera.far = 28;
    keyLight.shadow.camera.left = -6.5;
    keyLight.shadow.camera.right = 6.5;
    keyLight.shadow.camera.top = 6.5;
    keyLight.shadow.camera.bottom = -6.5;
    keyLight.shadow.bias = -0.0005;
    keyLight.shadow.normalBias = 0.02;
    scene.add(keyLight);

    const rimLight = new THREE.DirectionalLight(0x93c5fd, 0.9);
    rimLight.position.set(-7, 6, -7);
    scene.add(rimLight);

    // Subtle tabletop / studio ground plane with soft contact grounding
    const studioGroundGeo = new THREE.PlaneGeometry(60, 60);
    const studioGroundMat = new THREE.MeshStandardMaterial({
      color: '#0D1119',
      roughness: 0.92,
      metalness: 0.05,
    });
    const studioGround = new THREE.Mesh(studioGroundGeo, studioGroundMat);
    studioGround.rotation.x = -Math.PI / 2;
    studioGround.position.y = -0.34;
    studioGround.receiveShadow = true;
    scene.add(studioGround);

    // Board base frame + coordinate texture
    const maxAniso = renderer.capabilities.getMaxAnisotropy();
    const frameTex = createBoardFrameTexture(maxAniso);
    const lightSqTex = createWoodSquareTexture(true, maxAniso);
    const darkSqTex = createWoodSquareTexture(false, maxAniso);

    const frameGeo = new THREE.BoxGeometry(9.2, 0.3, 9.2);
    const frameMat = new THREE.MeshStandardMaterial({
      map: frameTex,
      roughness: 0.42,
      metalness: 0.12,
    });
    const frameMesh = new THREE.Mesh(frameGeo, frameMat);
    frameMesh.position.y = -0.17;
    frameMesh.receiveShadow = true;
    frameMesh.castShadow = true;
    scene.add(frameMesh);

    // Interactive Squares + Highlight overlays
    const squareHitMeshes: THREE.Mesh[] = [];
    const squareGeo = new THREE.BoxGeometry(SQUARE_SIZE, 0.04, SQUARE_SIZE);
    const lightMat = new THREE.MeshStandardMaterial({
      map: lightSqTex,
      roughness: 0.36,
      metalness: 0.04,
    });
    const darkMat = new THREE.MeshStandardMaterial({
      map: darkSqTex,
      roughness: 0.44,
      metalness: 0.04,
    });

    const overlayPlaneGeo = new THREE.PlaneGeometry(0.92, 0.92);
    const dotGeo = new THREE.CylinderGeometry(0.14, 0.14, 0.025, 24);
    const ringGeo = new THREE.RingGeometry(0.32, 0.43, 32);

    const selectedOverlayMat = new THREE.MeshBasicMaterial({
      color: '#D4A359',
      transparent: true,
      opacity: 0.42,
      depthWrite: false,
      polygonOffset: true,
      polygonOffsetFactor: -1,
    });
    const lastMoveOverlayMat = new THREE.MeshBasicMaterial({
      color: '#D4A359',
      transparent: true,
      opacity: 0.2,
      depthWrite: false,
      polygonOffset: true,
      polygonOffsetFactor: -1,
    });
    const checkOverlayMat = new THREE.MeshBasicMaterial({
      color: '#EF4444',
      transparent: true,
      opacity: 0.56,
      depthWrite: false,
      polygonOffset: true,
      polygonOffsetFactor: -1,
    });
    const hintOverlayMat = new THREE.MeshBasicMaterial({
      color: '#38BDF8',
      transparent: true,
      opacity: 0.44,
      depthWrite: false,
      polygonOffset: true,
      polygonOffsetFactor: -1,
    });
    const legalDotMat = new THREE.MeshBasicMaterial({
      color: '#10B981',
      transparent: true,
      opacity: 0.78,
    });
    const captureRingMat = new THREE.MeshBasicMaterial({
      color: '#EF4444',
      transparent: true,
      opacity: 0.88,
      side: THREE.DoubleSide,
    });

    const overlayMeshes = new Map<
      string,
      {
        plane: THREE.Mesh;
        dot: THREE.Mesh;
        ring: THREE.Mesh;
      }
    >();

    for (let rank = 1; rank <= 8; rank++) {
      for (let f = 0; f < 8; f++) {
        const sqName = `${FILES[f]}${rank}`;
        const isLight = (f + rank) % 2 === 1;
        const [wx, wz] = squareToWorld(sqName);

        const sqMesh = new THREE.Mesh(squareGeo, isLight ? lightMat : darkMat);
        sqMesh.position.set(wx, -0.02, wz);
        sqMesh.receiveShadow = true;
        sqMesh.userData = { square: sqName };
        sqMesh.layers.enable(1);
        scene.add(sqMesh);
        squareHitMeshes.push(sqMesh);

        const plane = new THREE.Mesh(overlayPlaneGeo, selectedOverlayMat);
        plane.rotation.x = -Math.PI / 2;
        plane.position.set(wx, 0.005, wz);
        plane.visible = false;
        scene.add(plane);

        const dot = new THREE.Mesh(dotGeo, legalDotMat);
        dot.position.set(wx, 0.015, wz);
        dot.visible = false;
        scene.add(dot);

        const ring = new THREE.Mesh(ringGeo, captureRingMat);
        ring.rotation.x = -Math.PI / 2;
        ring.position.set(wx, 0.012, wz);
        ring.visible = false;
        scene.add(ring);

        overlayMeshes.set(sqName, { plane, dot, ring });
      }
    }
      return {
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
    };
}