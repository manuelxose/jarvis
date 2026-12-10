// Pass 07: wavefronts. Outwards for the voice, inwards for the microphone, in step for thought.
uniform vec4 uPulses[4];   // x = seconds since the onset (negative: idle), y = strength

void main() {
  vec2 p = vP;
  float r = length(p);
  vec3 col = vec3(0.0);
  float field = smoothstep(1.82, 1.95, r) * (1.0 - smoothstep(2.75, 2.98, r));

  // A speech onset sends a shell of light across the sectors and the instruments; inside the triangle the core flash carries it.
  for (int i = 0; i < 4; i++) {
    float age = uPulses[i].x;
    if (age < 0.0) continue;
    float life = sat(age / 0.9);
    float R = 0.3 + 2.7 * (1.0 - (1.0 - life) * (1.0 - life));
    float w = 0.03 + 0.08 * life;
    col += mix(uPlasma, uCyan, sat(life * 1.6)) * exp(-pow((r - R) / w, 2.0)) * uPulses[i].y * pow(1.0 - life, 1.5) * 1.1 * smoothstep(0.9, 1.75, r);
  }

  // Low frequencies roll long waves through the outer field.
  col += uCyan * pow(sat(sin(r * 8.0 - uWaveOut * 5.0)), 6.0) * field * uBass * 0.55;

  // Listening: wavefronts converge on the core, as deep as the microphone is loud. The ring keeps the state readable in silence.
  col += uTint * pow(sat(sin(r * 13.0 + uWaveIn * 6.0)), 8.0) * field * uListen * (0.10 + 1.1 * uMic);
  col += uTint * line(r - 1.90, 0.006) * uListen * (0.5 + uMic);

  // Thinking: three shells contract onto the core in step.
  for (int k = 0; k < 3; k++) {
    float ph = fract(uThinkPhase + float(k) / 3.0);
    float R = mix(1.72, 0.45, ph * ph);
    col += uCyan * exp(-pow((r - R) / 0.012, 2.0)) * uThink * 0.5 * sin(ph * PI);
  }

  gl_FragColor = vec4(col * uPower * uExposure, 0.0);
}
