// Shared by every layer. Units are the HUD's: 1 = half the core side, y grows downwards, 0 degrees at the top, clockwise.
varying vec2 vP;

uniform float uTime, uDeltaTime, uExtent, uPx, uExposure, uPower, uState, uSpeechActive;
uniform vec2 uResolution;
uniform float uAudioRMS, uAudioPeak, uBass, uLowMid, uHighMid, uTreble, uSpectralFlux, uPulse;
uniform float uPlasmaDensity, uTurbulence, uCoreIntensity, uHologramOpacity, uOpticalDistortion;
uniform float uFlow, uWaveOut, uWaveIn, uThinkPhase;
uniform float uIgnition, uFormation, uCoreIgnite, uAssembled, uListen, uThink, uError, uMic;
uniform vec3 uDeep, uBlue, uCyan, uPlasma, uHighlight, uHot, uTint, uWarn;
uniform sampler2D uNoise;

const float PI = 3.14159265;

float sat(float x) { return clamp(x, 0.0, 1.0); }
float degOf(vec2 p) { return mod(degrees(atan(p.x, -p.y)) + 360.0, 360.0); }
vec2 rot(vec2 p, float a) { float c = cos(a), s = sin(a); return vec2(c * p.x - s * p.y, s * p.x + c * p.y); }

// Analytic anti-aliasing: one pixel of ramp, so no post-process AA pass is needed.
float fill(float d) { return sat(0.5 - d / uPx); }
float line(float x, float halfWidth) { return sat((halfWidth - abs(x)) / uPx + 0.5); }

float sdBox(vec2 p, vec2 b) {
  vec2 q = abs(p) - b;
  return length(max(q, 0.0)) + min(max(q.x, q.y), 0.0);
}

// Equilateral triangle, apex down on screen.
float sdTriangle(vec2 p, float inradius, float corner) {
  const float s = 1.7320508;
  float k = (inradius - corner) * s;
  p.x = abs(p.x) - k;
  p.y += k / s;
  if (p.x + s * p.y > 0.0) p = vec2(p.x - s * p.y, -s * p.x - p.y) / 2.0;
  p.x -= clamp(p.x, -2.0 * k, 0.0);
  return -length(p) * sign(p.y) - corner;
}

// Light bends around the core: a weak magnifier, so what lies behind the source is seen displaced.
vec2 lens(vec2 p) { return p * (1.0 - uOpticalDistortion * (0.10 + 0.05 * uPulse) * exp(-dot(p, p) / 0.3)); }

// Interleaved gradient noise: decorrelates the start of each ray so few steps do not band.
float ign(vec2 px) { return fract(52.9829189 * fract(dot(px, vec2(0.06711056, 0.00583715)))); }

// Value noise from one fetch: the texture's green is its red moved by (37, 17), i.e. the next slice in z.
float noise3(vec3 x) {
  vec3 i = floor(x), f = fract(x);
  f = f * f * (3.0 - 2.0 * f);
  vec2 uv = i.xy + vec2(37.0, 17.0) * i.z + f.xy;
  vec2 rg = textureLod(uNoise, (uv + 0.5) / 256.0, 0.0).yx;
  return mix(rg.x, rg.y, f.z);
}
