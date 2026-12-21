/**
 * MAX OS Visual State Mapper
 * Responsibility: Maps raw KernelState to visual presentation modes.
 * This is a pure mapping layer to separate logic from aesthetics.
 */

export const VISUAL_MODES = {
  CALM: 'calm',
  PULSE: 'pulse',
  TURBULENCE: 'turbulence',
  WAVE: 'wave',
  DIM: 'dim',
  FREEZE: 'freeze'
};

const STATE_TO_VISUAL_MAP = {
  // READY states
  READY: VISUAL_MODES.CALM,
  IDLE: VISUAL_MODES.CALM,
  BOOTING: VISUAL_MODES.CALM,
  CONNECTING: VISUAL_MODES.CALM,

  // Active interaction states
  LISTENING: VISUAL_MODES.PULSE,
  THINKING: VISUAL_MODES.TURBULENCE,
  EXECUTING: VISUAL_MODES.TURBULENCE,
  RECOVERING: VISUAL_MODES.TURBULENCE,
  SPEAKING: VISUAL_MODES.WAVE,

  // Degraded states
  DEGRADED: VISUAL_MODES.DIM,
  DIAGNOSTIC: VISUAL_MODES.DIM,

  // Error/Final states
  ERROR: VISUAL_MODES.FREEZE,
  SHUTTING_DOWN: VISUAL_MODES.FREEZE,
};

/**
 * Maps a KernelState string to a visual presentation mode.
 * @param {string} kernelState 
 * @returns {string} One of VISUAL_MODES
 */
export const mapKernelStateToVisual = (kernelState) => {
  return STATE_TO_VISUAL_MAP[kernelState?.toUpperCase()] || VISUAL_MODES.CALM;
};

/* 
USAGE EXAMPLE:

import { mapKernelStateToVisual, VISUAL_MODES } from '../utils/StateMapper';

const MyComponent = ({ systemState }) => {
  const visualMode = mapKernelStateToVisual(systemState);
  
  // Use visualMode to drive animations
  if (visualMode === VISUAL_MODES.TURBULENCE) {
     // ... trigger heavy shake ...
  }
}
*/
