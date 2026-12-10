// Pass 05: the ten electromagnetic sectors behind the triangle, and the calibration ring that closes the field.
uniform float uSeg[10];   // intensity of each sector, clockwise from the top
uniform float uSegGain;
uniform float uField;     // outward push of the field under low frequencies

void main() {
  vec2 p = vP;
  float r = length(p);
  float deg = degOf(p);
  vec3 col = vec3(0.0);
  // A starved emitter cools: the white goes first, blue is what is left.
  float warm = sat(uPower * 1.3);
  vec3 hot = mix(uBlue, uHot, warm);

  if (r > 0.7 && r < 1.74) {
    float k = mod(deg + 18.0, 360.0) / 36.0;
    float i = floor(k);
    float cd = (k - i) * 36.0 - 18.0;
    vec2 cell = vec2(radians(cd) * r, r - 1.22);
    float dWin = sdBox(cell, vec2(radians(13.0) * r, 0.45) - 0.04) - 0.04;
    float win = fill(dWin);
    float lit = sat(uIgnition * 10.0 - i) * uSeg[int(i)] * uPower;   // they light one after another
    float wt = cd / 13.0, wr = cell.y / 0.45;
    float heart = exp(-(wt * wt * 1.5 + wr * wr * 1.6));
    // One pair of hairline slits; no grille: an emitter is a light, not a panel.
    float micro = 1.0 - 0.35 * line(abs(cell.y) - 0.3, 0.006);
    col += (mix(uBlue, uCyan, 0.6) * (1.0 - heart) + uPlasma * heart * 0.8 * warm + hot * heart * heart * uSegGain * 0.75) * win * lit * micro;
    col += uCyan * lit * 0.08 * exp(-max(dWin, 0.0) / 0.03) * (1.0 - win);
  }

  if (r > 1.6 && r < 2.1) {
    float ring = sat(uIgnition * 1.6 - 0.6) * uPower;   // closes once the sectors are lit
    float r0 = 1.80 + uField * 0.035;
    float saw = fract(deg / 4.0);
    float teeth = fill(max(r - r0, r0 - 0.075 * (1.0 - saw) - r));
    col += mix(uBlue, uPlasma * 1.3 + uHot * 0.5, warm) * teeth * ring;
    col += hot * 3.0 * line(r - r0, 0.009) * ring;
    // Fine calibration ticks, a longer one every ten degrees. Fixed lengths: they measure nothing.
    float td = mod(deg + 1.0, 2.0) - 1.0;
    float major = step(abs(mod(deg + 5.0, 10.0) - 5.0), 0.5);
    float len = 0.04 + 0.045 * major;
    col += mix(uBlue, uHighlight, warm) * line(radians(td) * r, 0.0035) * line(r - (r0 + 0.035 + len * 0.5), len * 0.5) * 0.8 * ring;
    col += uCyan * 0.16 * exp(-abs(r - r0) / 0.06) * ring;
  }

  gl_FragColor = vec4(col * uExposure, 0.0);
}
