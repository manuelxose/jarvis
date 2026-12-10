// Pass 02: what holds the energy. It stays near black; only its edges catch the light of what it contains.
void main() {
  vec2 p = vP;
  float r = length(p);
  float deg = degOf(p);
  float cd = mod(deg + 18.0, 36.0) - 18.0;    // degrees from the centre of the nearest sector
  float arc = radians(abs(cd)) * r;
  float gap = radians(13.0) * r;              // half-width of a sector window at this radius
  float cage = line(r - 1.22, 0.48);
  float bar = cage * sat((arc - gap) / uPx + 0.5);

  vec3 col = vec3(0.0);
  // Separator bars: a faint sheen that is darkest on the centre line, with a hairline where they meet a window.
  float across = (arc - gap) / max(radians(5.0) * r, 1e-3);
  col += uDeep * bar * (0.10 + 0.16 * (1.0 - across) * (1.0 - across));
  col += uCyan * cage * line(arc - gap - 0.014, 0.004) * 0.09;
  col += uCyan * bar * line(arc - radians(18.0) * r, 0.003) * line(r - 1.22, 0.25) * 0.07;
  // Cage rings, and the grooved collar the calibration ring sits on.
  col += uCyan * (line(r - 0.745, 0.005) + line(r - 1.695, 0.005)) * 0.11;
  col += uCyan * line(r - 1.757, 0.004) * 0.14;

  gl_FragColor = vec4(col * (0.4 + 0.6 * uPower) * uAssembled * uExposure, 0.0);
}
