// Pass 04: the source. A white-hot point, the shells of glass around it and the light it throws.
void main() {
  vec2 p = vP;
  float r = length(p);
  float ang = atan(p.x, -p.y);
  float I = uCoreIntensity * uPower * uCoreIgnite * (0.7 + 0.6 * uAudioRMS + 0.45 * uPulse + 0.3 * uThink);
  vec3 col = vec3(0.0);

  if (r < 1.3) {
    col += uHot * (5.0 * exp(-r * r / 0.006) + 0.45 * exp(-r * r / 0.025));
    // Corona: small turbulence that only lives next to the source.
    float n = 0.6 * noise3(vec3(p * 9.0, uFlow * 1.3)) + 0.4 * noise3(vec3(p * 21.0, uFlow * 2.1));
    col += uPlasma * 0.9 * exp(-r / 0.13) * (0.45 + 1.1 * n * (1.0 + uTreble));
    // Nested shells: a sphere of thin glass is brightest at its limb, which is what Fresnel reflection does.
    for (int k = 0; k < 3; k++) {
      float fk = float(k);
      float R = 0.19 + 0.105 * fk;
      float x = r / R;
      float limb = x < 1.0 ? 1.0 / sqrt(max(1.0 - x * x, 0.015)) - 1.0 : 0.0;
      float arcs = smoothstep(-0.2, 0.5, sin(ang * (2.0 + fk) + uFlow * (0.5 - 0.35 * fk) + fk * 2.1));
      col += mix(uCyan, uHighlight, 0.5) * limb * (0.085 - 0.02 * fk) * (0.35 + 0.65 * arcs) * fill(r - R);
    }
    // Fine optical contours.
    float dash = step(0.5, fract(ang * 14.0 / PI + uFlow * 0.15));
    col += uHighlight * (line(r - 0.455, 0.0035) * 0.5 + line(r - 0.487, 0.0025) * 0.35 * dash);
    // Interference wavefronts leaving the source; their depth follows the voice.
    float w = sin(r * 70.0 - uWaveOut * 7.0);
    col += uCyan * smoothstep(0.55, 1.0, w) * exp(-r / 0.3) * (0.10 + 0.8 * uAudioRMS) * step(0.12, r);
    // Scattering: faint streaks along the radius.
    float rays = pow(noise3(vec3(cos(ang) * 4.0, sin(ang) * 4.0, uFlow * 0.4)), 3.0);
    col += uCyan * rays * 0.6 * exp(-r / 0.22);
  }

  // The lens stretches the source into a thin horizontal streak.
  float streak = 0.5 * exp(-abs(p.y) / 0.012) + 0.1 * exp(-abs(p.y) / 0.05);
  col += mix(uCyan, uHot, 0.6) * streak * exp(-abs(p.x) / 1.3);
  // and into two beams that leave the reactor sideways: they grow outside the body, where nothing else is lit.
  col += uCyan * (0.10 * exp(-abs(p.y) / 0.16) + 0.22 * exp(-abs(p.y) / 0.035)) * smoothstep(0.5, 1.9, abs(p.x)) * exp(-abs(p.x) / 3.0);

  gl_FragColor = vec4(col * I * uExposure, 0.0);
}
