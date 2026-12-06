import * as THREE from 'three';

export const FILES = ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h'] as const;
export const SQUARE_SIZE = 1.0;

export function squareToWorld(square: string): [number, number] {
  const fileIdx = FILES.indexOf(square[0] as (typeof FILES)[number]);
  const rankIdx = Number(square[1]) - 1;
  const x = (fileIdx - 3.5) * SQUARE_SIZE;
  const z = (3.5 - rankIdx) * SQUARE_SIZE;
  return [x, z];
}

export function createWoodSquareTexture(
  isLight: boolean,
  maxAnisotropy: number,
): THREE.CanvasTexture {
  const canvas = document.createElement('canvas');
  canvas.width = 256;
  canvas.height = 256;
  const ctx = canvas.getContext('2d')!;

  ctx.fillStyle = isLight ? '#DEC8A4' : '#583B28';
  ctx.fillRect(0, 0, 256, 256);

  for (let i = 0; i < 65; i++) {
    const y = (i / 65) * 256;
    ctx.strokeStyle = isLight
      ? `rgba(148, 108, 66, ${0.04 + (i % 5) * 0.015})`
      : `rgba(26, 15, 9, ${0.09 + (i % 4) * 0.025})`;
    ctx.lineWidth = 1 + (i % 3);
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.bezierCurveTo(85, y + Math.sin(i) * 4, 170, y - Math.cos(i) * 4, 256, y);
    ctx.stroke();
  }

  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.anisotropy = maxAnisotropy;
  return texture;
}

export function createBoardFrameTexture(maxAnisotropy: number): THREE.CanvasTexture {
  const canvas = document.createElement('canvas');
  canvas.width = 1024;
  canvas.height = 1024;
  const ctx = canvas.getContext('2d')!;

  ctx.fillStyle = '#241812';
  ctx.fillRect(0, 0, 1024, 1024);
  ctx.strokeStyle = 'rgba(212, 163, 89, 0.48)';
  ctx.lineWidth = 4;
  ctx.strokeRect(52, 52, 920, 920);
  ctx.fillStyle = '#D4A359';
  ctx.font = '600 26px "JetBrains Mono", monospace';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';

  const boardPx = 880;
  const start = (1024 - boardPx) / 2;
  const step = boardPx / 8;

  for (let i = 0; i < 8; i++) {
    const fileChar = FILES[i].toUpperCase();
    const x = start + step * (i + 0.5);
    ctx.fillText(fileChar, x, 992);
    ctx.fillText(fileChar, x, 32);

    const rankChar = String(8 - i);
    const y = start + step * (i + 0.5);
    ctx.fillText(rankChar, 30, y);
    ctx.fillText(rankChar, 994, y);
  }

  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.anisotropy = maxAnisotropy;
  return texture;
}
