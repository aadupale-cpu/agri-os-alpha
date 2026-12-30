import { useEffect, useState } from 'react';

export interface OrientationState {
  orientation: 'portrait' | 'landscape';
  width: number;
  height: number;
}

function readOrientation(): OrientationState {
  if (typeof window === 'undefined') {
    return { orientation: 'landscape', width: 1280, height: 800 };
  }
  const width = window.innerWidth;
  const height = window.innerHeight;
  const landscape = width >= height && width >= 640;
  return {
    orientation: landscape ? 'landscape' : 'portrait',
    width,
    height,
  };
}

export function useOrientation(): OrientationState {
  const [state, setState] = useState<OrientationState>(readOrientation);

  useEffect(() => {
    const update = () => setState(readOrientation());
    window.addEventListener('resize', update);
    window.addEventListener('orientationchange', update);
    return () => {
      window.removeEventListener('resize', update);
      window.removeEventListener('orientationchange', update);
    };
  }, []);

  return state;
}
