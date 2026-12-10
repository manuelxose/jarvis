// Pass 06: the projection around and over the reactor. Three planes at slightly different depths, none of them solid.
uniform float uScan;           // degrees of the scanning field
uniform float uInterference;

void main() {
  vec2 p = lens(vP);
  float r = length(p);
  float deg = degOf(p);
  vec3 col = vec3(0.0);
  float alpha = 0.0;
  float scanline = 0.5 + 0.5 * sin(gl_FragCoord.y * 2.094);

  // Plane 0: the projection band. A thin film: brightest where it is seen edge-on, crossed by interference bands.
  float top = radians(mod(deg + 180.0, 360.0) - 180.0) * r;
  float bottom = radians(deg - 180.0) * r;
  float notch = max(line(top, 0.3), line(bottom, 0.3));
  float x = (r - 2.13) / 0.13;
  float band = (1.0 - smoothstep(0.55, 1.0, abs(x))) * (1.0 - notch);   // a film has no hard edge
  float fringes = 0.5 + 0.5 * sin(r * 240.0 + 2.5 * sin(radians(deg) * 6.0 + uFlow * 0.7) + 3.0 * uHighMid * sin(radians(deg) * 17.0 - uFlow * 3.0));
  col += mix(uBlue, uCyan, 0.35) * band * (0.16 + 0.3 * uInterference * fringes + 0.2 * x * x) * (0.92 + 0.08 * scanline);
  alpha += band * 0.12;
  // Segmented indicators ride on the film. Their pattern is fixed; only the measured lower mids of the voice light more of them.
  float cellId = floor(deg / 7.5);
  float held = noise3(vec3(cellId * 0.37, 1.7, 3.3));
  col += uCyan * step(0.1, fract(deg / 7.5)) * line(r - 2.13, 0.04) * smoothstep(0.4, 0.7, held + 0.6 * uLowMid) * (1.0 - notch) * 0.5;
  col += uCyan * (line(r - 2.0, 0.004) + line(r - 2.26, 0.004)) * (1.0 - notch) * 0.8;
  col += uCyan * (line(abs(top) - 0.3, 0.004) + line(abs(bottom) - 0.3, 0.004)) * line(r - 2.13, 0.13) * 0.9;

  // A scanning field sweeps the instruments: a hairline with light trailing behind it.
  float behind = mod(uScan - deg + 360.0, 360.0);
  float field = line(r - 2.62, 0.3);   // outside the band only
  col += uCyan * exp(-behind / 24.0) * field * 0.05 * (0.8 + 0.2 * scanline);
  col += uHighlight * line(radians(min(behind, 360.0 - behind)) * r, 0.004) * field * 0.2;

  // Plane 1, behind the reactor and seen smaller: a polar registration grid.
  float rb = r * 1.03;
  float grid = max(line(mod(rb + 0.11, 0.22) - 0.11, 0.0025), line(radians(mod(deg + 7.5, 15.0) - 7.5) * rb, 0.0025));
  col += uBlue * grid * 0.14 * fill(rb - 1.74) * step(0.5, rb);

  // Plane 2, in front: the glass over the reactor. Only its limb and a drifting sheen show.
  float dome = fill(r - 1.76);
  float sheen = noise3(vec3(p * 0.9 + vec2(uFlow * 0.05, 0.0), 1.7));
  col += uCyan * dome * (0.10 * pow(sat(r / 1.76), 10.0) + 0.025 * smoothstep(0.55, 0.8, sheen));

  // Error: four amber brackets close around the containment.
  float bracket = line(r - 1.90, 0.012) * step(abs(mod(deg + 45.0, 90.0) - 45.0), 14.0);
  col += uWarn * bracket * 1.8 * uError;

  // Projection noise: fine and fast, a little stronger when the voice has high frequencies.
  float grain = 1.0 + (0.12 + 0.25 * uTreble) * (noise3(vec3(gl_FragCoord.xy * 0.71, uTime * 24.0)) - 0.5);
  float live = uHologramOpacity * uAssembled * (0.12 + 0.88 * uPower);
  gl_FragColor = vec4(col * grain * live * uExposure, alpha * live);
}
