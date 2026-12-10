// Pass 03: the contained energy. A shallow triangular volume is integrated front to back: every step adds the light
// of the plasma it crosses and removes what that plasma absorbs. The triangle distance field is the containment wall.
uniform int uSteps;
uniform int uOctaves;

float tri(vec2 p) { return sdTriangle(p, 0.86, 0.05); }

float fbm(vec3 p) {
  float a = 0.5, s = 0.0;
  for (int i = 0; i < 5; i++) {
    if (i >= uOctaves) break;
    s += a * noise3(p);
    p = p * 2.03 + vec3(17.1, 9.2, 5.3);
    a *= 0.5;
  }
  return s;
}

void main() {
  vec2 p = lens(vP);
  float d0 = tri(p);
  if (d0 > 0.12) discard;

  float t = uFlow;
  // Domain warp, once per ray: two slow fields push the turbulence around so it never repeats in place.
  vec2 warp = vec2(
    noise3(vec3(p * 1.3, t * 0.21)) + 0.5 * noise3(vec3(p * 2.9 + 3.1, t * 0.33)),
    noise3(vec3(p * 1.3 + 7.7, t * 0.21 + 4.0)) + 0.5 * noise3(vec3(p * 2.9 - 5.2, t * 0.33 + 2.0))) - 0.75;
  warp *= 0.35 + uTurbulence * (0.6 + 1.2 * uHighMid);

  float gain = uPower * (0.8 + 0.9 * uAudioRMS + 0.4 * uPulse);
  float dz = 2.0 / float(uSteps);
  float jitter = ign(gl_FragCoord.xy);
  float T = 1.0;
  vec3 acc = vec3(0.0);
  for (int i = 0; i < 64; i++) {
    if (i >= uSteps || T < 0.02) break;
    float z = -1.0 + (float(i) + jitter) * dz;
    vec2 q = p * (1.0 + 0.09 * z);          // deeper slices are seen smaller: parallax between the layers
    float d = tri(q);
    if (d > 0.0) continue;
    // Where the energy sits: pressed against the wall, thinner inside, gathered again around the core.
    float wall = exp(-pow((d + 0.235) / 0.15, 2.0));
    float coreward = exp(-dot(q, q) / (0.2 + 0.3 * uBass));
    float shape = smoothstep(0.0, -0.07, d) * (0.03 + wall + (0.06 + 0.5 * uBass + 0.7 * uThink) * coreward) * (1.0 - z * z);
    // It circulates slowly and drifts through the depth of the volume.
    vec3 s = vec3(rot(q, t * 0.08) + warp, z * 0.55 + t * 0.16);
    float n = fbm(s * 3.3);
    float ridge = 1.0 - abs(2.0 * noise3(s * 7.5 + vec3(0.0, 0.0, t * 0.5)) - 1.0);
    float filament = pow(ridge, 9.0) * (0.3 + 1.4 * uTreble);
    float sparkle = pow(noise3(vec3(q * 23.0, t * 3.0 + z)), 14.0) * uTreble * 9.0;
    // While it forms it condenses out of the noise, wall first.
    float formed = smoothstep(0.0, 0.25, uFormation * 1.4 - (1.0 - n) * 0.55 - (1.0 - wall) * 0.12);
    float body = shape * (0.5 + 1.5 * n * n) * formed * uPlasmaDensity;
    float threads = shape * (filament + sparkle) * formed * uPlasmaDensity;
    float dens = body + threads;

    // The body stays blue however loud the voice is: level raises its radiance, and only the filaments reach white.
    float heat = min(body * gain, 1.6);
    vec3 e = mix(uDeep, uBlue, sat(heat * 2.4));
    e = mix(e, uCyan, sat(heat * 0.9 - 0.4));
    float a = 1.0 - exp(-dens * 2.4 * dz);
    acc += T * (e * (0.55 + 0.45 * heat) + uHot * threads * gain * 1.1) * a;
    T *= 1.0 - a;
  }
  acc *= 0.3 + 0.7 * uPower;

  // Dark structure: a frame around the field and the rail on the inner side of the band; their edges catch light.
  float frame = line(d0 - 0.04, 0.062);
  float rail = line(d0 + 0.47, 0.03);
  vec3 col = acc * (1.0 - 0.92 * rail) * (1.0 - frame);
  float rim = 0.3 + 0.7 * uPower;
  col += uCyan * (line(d0 - 0.106, 0.004) + 0.7 * line(d0 + 0.026, 0.004)) * 0.24 * rim;
  col += uHighlight * line(d0 + 0.43, 0.003) * 0.3 * rim * uFormation;
  col += uDeep * 0.5 * fill(d0 + 0.5) * rim * uFormation;   // the well inside the band is dark, not empty
  float inside = fill(d0);
  float alpha = max(max(frame, rail * inside) * 0.97, inside * max(1.0 - T, 0.9));

  gl_FragColor = vec4(col * uExposure, alpha);
}
