uniform float uExtent;
varying vec2 vP;

void main() {
  vec4 w = modelMatrix * vec4(position, 1.0);
  vP = vec2(w.x, -w.y) * uExtent;
  gl_Position = vec4(w.xy, 0.0, 1.0);
}
