import { DISC, PALETTE } from "./look.ts";
import type { Painter, Scene } from "./painter.ts";

const BREATH_PERIOD = 20 * Math.PI;
const LID_SCALE = 1.5;
const TEETH: [number, number, number, number, number, number][] = [
  [0.0, 0.13, 0.24, 0.12, 0.7, 0.0],
  [1.1, 0.08, 0.16, 0.1, 0.5, 1.3],
  [2.15, 0.12, 0.26, 0.11, 0.9, 2.1],
  [3.3, 0.07, 0.14, 0.09, 0.6, 0.4],
  [4.2, 0.11, 0.22, 0.1, 0.8, 2.8],
  [5.25, 0.08, 0.15, 0.1, 0.4, 1.9],
];

const TEETH_GLSL = TEETH.map(
  ([center, height, left, right, speed, phase]) =>
    `  radius += tooth(theta, ${center.toFixed(2)}, ${height.toFixed(2)}, ${left.toFixed(2)}, ${right.toFixed(2)}, ${speed.toFixed(2)}, ${phase.toFixed(2)});`,
).join("\n");

const VERTEX = `
attribute vec2 a_position;
void main() {
  gl_Position = vec4(a_position, 0.0, 1.0);
}
`;

const FRAGMENT = `
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif

uniform vec2 u_res;
uniform float u_time;
uniform float u_bright;
uniform float u_halo;
uniform float u_spin;
uniform float u_breath;
uniform float u_amp;
uniform float u_lid;
uniform float u_iris;
uniform float u_gray;
uniform float u_level;
uniform float u_glitch;
uniform float u_seed;
uniform float u_r;
uniform vec3 u_background;
uniform vec3 u_haloColor;
uniform vec3 u_rimColor;
uniform vec3 u_disc;
uniform vec3 u_shell;
uniform vec3 u_sclera;
uniform vec3 u_irisLight;
uniform vec3 u_irisColor;
uniform vec3 u_pupil;
uniform vec3 u_glint;
uniform vec3 u_scleraGray;

float hash(vec2 p) {
  vec3 q = fract(vec3(p.xyx) * 0.1031);
  q += dot(q, q.yzx + 33.33);
  return fract((q.x + q.y) * q.z);
}

float inside(float d) {
  return 1.0 - smoothstep(-1.0, 1.0, d);
}

float tooth(float theta, float center, float height, float left, float right, float speed, float phase) {
  float d = mod(theta - center + 3.14159265, 6.2831853) - 3.14159265;
  float k = max(0.0, 1.0 - abs(d) / (d < 0.0 ? left : right));
  return height * (0.7 + 0.3 * u_amp * sin(speed * u_breath + phase)) * pow(k, 1.6);
}

float shellRadius(float theta) {
  float radius = 0.8 + u_amp * 0.015 * sin(3.0 * theta + 0.4 * u_breath);
${TEETH_GLSL}
  return radius;
}

vec3 eye(vec3 color) {
  return mix(color, u_scleraGray, u_gray) * u_bright;
}

void main() {
  vec2 frag = vec2(gl_FragCoord.x, u_res.y - gl_FragCoord.y);
  if (u_glitch > 0.0) {
    float block = floor(frag.y / 24.0);
    float height = 6.0 + 18.0 * hash(vec2(block, u_seed));
    float band = floor(frag.y / height);
    float pick = hash(vec2(band, u_seed + 7.0));
    if (pick > 0.5) {
      frag.x += (hash(vec2(u_seed, band)) - 0.5) * 0.08 * u_res.x;
    }
  }
  vec2 p = frag - 0.5 * u_res;
  float r = u_r;
  float d = length(p);

  vec3 color = u_background * u_bright;
  float glow = u_halo * u_bright * (1.0 + 0.3 * u_level);
  color = mix(color, u_haloColor, clamp(0.9 * glow * exp(-max(d - r, 0.0) / (0.07 * r)), 0.0, 1.0));

  color = mix(color, u_disc * u_bright, inside(d - r));

  float rimWidth = 0.015 * r * (1.0 + 2.0 * u_level);
  float rimAlpha = min(1.0, 0.75 + 0.25 * u_level);
  color = mix(color, u_rimColor * u_bright, rimAlpha * inside(abs(d - r) - 0.5 * rimWidth));

  float theta = atan(p.y, p.x) - u_spin;
  float shell = r * shellRadius(theta);
  color = mix(color, u_shell * u_bright, inside(d - shell));

  vec2 bowl = vec2(-0.02 * r + 0.01 * r * sin(u_spin), 0.02 * r);
  vec2 q = p - bowl;
  float cup = 0.6 * r;
  float lidY = cup - u_lid * 2.0 * cup;
  float tilt = radians(6.0);
  float below = q.x * sin(tilt) + (q.y - lidY) * cos(tilt);
  float open = inside(length(q) - cup) * (1.0 - inside(below));
  color = mix(color, eye(u_sclera), open);

  vec2 c = q - vec2(-0.04 * r, 0.0);
  float pulse = 1.0 + 0.06 * u_iris * sin(6.2831853 * 2.0 * u_time);
  float ci = length(c);
  color = mix(color, eye(u_irisLight), open * inside(ci - 0.44 * r * pulse));
  color = mix(color, eye(u_irisColor), open * inside(ci - 0.32 * r * pulse));
  color = mix(color, eye(u_pupil), open * inside(ci - 0.19 * r * pulse));
  color = mix(color, eye(u_glint), open * inside(length(c - vec2(0.2 * r, 0.17 * r)) - 0.08 * r));

  color += (hash(frag + fract(u_time) * 97.0) - 0.5) * 0.06;
  color *= 0.94 + 0.06 * step(2.0, mod(frag.y, 4.0));
  gl_FragColor = vec4(color, 1.0);
}
`;

const COLORS = {
  u_background: PALETTE.background,
  u_haloColor: PALETTE.halo,
  u_rimColor: PALETTE.rim,
  u_disc: PALETTE.disc,
  u_shell: PALETTE.shell,
  u_sclera: PALETTE.sclera,
  u_irisLight: "#cdd7fa",
  u_irisColor: PALETTE.iris,
  u_pupil: PALETTE.pupil,
  u_glint: PALETTE.glint,
  u_scleraGray: PALETTE.scleraGray,
};

const NAMES = [
  "u_res",
  "u_time",
  "u_bright",
  "u_halo",
  "u_spin",
  "u_breath",
  "u_amp",
  "u_lid",
  "u_iris",
  "u_gray",
  "u_level",
  "u_glitch",
  "u_seed",
  "u_r",
  ...Object.keys(COLORS),
];

interface Program {
  program: WebGLProgram;
  buffer: WebGLBuffer;
  uniforms: Map<string, WebGLUniformLocation>;
}

function rgb(hex: string): [number, number, number] {
  const value = Number.parseInt(hex.slice(1), 16);
  return [
    ((value >> 16) & 255) / 255,
    ((value >> 8) & 255) / 255,
    (value & 255) / 255,
  ];
}

function compile(
  gl: WebGLRenderingContext,
  type: number,
  source: string,
): WebGLShader {
  const shader = gl.createShader(type);
  if (!shader) {
    throw new Error("WebGL: шейдер не создан");
  }
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
    const log = gl.getShaderInfoLog(shader);
    gl.deleteShader(shader);
    throw new Error(`WebGL: шейдер не собран: ${log}`);
  }
  return shader;
}

function build(gl: WebGLRenderingContext): Program {
  const vertex = compile(gl, gl.VERTEX_SHADER, VERTEX);
  const fragment = compile(gl, gl.FRAGMENT_SHADER, FRAGMENT);
  const program = gl.createProgram();
  if (!program) {
    throw new Error("WebGL: программа не создана");
  }
  gl.attachShader(program, vertex);
  gl.attachShader(program, fragment);
  gl.linkProgram(program);
  gl.deleteShader(vertex);
  gl.deleteShader(fragment);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    const log = gl.getProgramInfoLog(program);
    gl.deleteProgram(program);
    throw new Error(`WebGL: программа не связана: ${log}`);
  }
  const buffer = gl.createBuffer();
  if (!buffer) {
    gl.deleteProgram(program);
    throw new Error("WebGL: буфер не создан");
  }
  gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
  gl.bufferData(
    gl.ARRAY_BUFFER,
    new Float32Array([-1, -1, 3, -1, -1, 3]),
    gl.STATIC_DRAW,
  );
  gl.useProgram(program);
  const position = gl.getAttribLocation(program, "a_position");
  gl.enableVertexAttribArray(position);
  gl.vertexAttribPointer(position, 2, gl.FLOAT, false, 0, 0);
  const uniforms = new Map<string, WebGLUniformLocation>();
  for (const name of NAMES) {
    const location = gl.getUniformLocation(program, name);
    if (!location) {
      gl.deleteBuffer(buffer);
      gl.deleteProgram(program);
      throw new Error(`WebGL: нет uniform ${name}`);
    }
    uniforms.set(name, location);
  }
  for (const [name, hex] of Object.entries(COLORS)) {
    gl.uniform3fv(uniforms.get(name) ?? null, rgb(hex));
  }
  return { program, buffer, uniforms };
}

export function shader(canvas: HTMLCanvasElement): Painter {
  const gl = canvas.getContext("webgl", {
    premultipliedAlpha: false,
    antialias: true,
  });
  if (!gl) {
    throw new Error("WebGL недоступен");
  }
  let state: Program | null = build(gl);
  let spinAngle = 0;
  let tau = 0;
  let lastT: number | null = null;

  const onLost = (event: Event) => {
    event.preventDefault();
    state = null;
  };
  const onRestored = () => {
    state = build(gl);
    gl.viewport(0, 0, canvas.width, canvas.height);
  };
  canvas.addEventListener("webglcontextlost", onLost);
  canvas.addEventListener("webglcontextrestored", onRestored);

  const set = (name: string, value: number) => {
    gl.uniform1f(state?.uniforms.get(name) ?? null, value);
  };

  return {
    resize(width, height) {
      gl.viewport(0, 0, width, height);
    },

    draw(scene: Scene) {
      const { look, width, height } = scene;
      const dt = lastT === null ? 0 : scene.t - lastT;
      lastT = scene.t;
      spinAngle = (spinAngle + look.spin * dt) % (2 * Math.PI);
      tau = (tau + look.breath * dt) % BREATH_PERIOD;
      if (!state) {
        return;
      }
      const pulse = look.levelGain * scene.level;
      gl.uniform2f(state.uniforms.get("u_res") ?? null, width, height);
      set("u_time", scene.t % 60);
      set("u_bright", look.brightness);
      set("u_halo", look.halo);
      set("u_spin", spinAngle);
      set("u_breath", tau);
      set("u_amp", Math.min(1, look.breath));
      set("u_lid", LID_SCALE * look.lid + 0.25 * pulse);
      set("u_iris", look.irisPulse);
      set("u_gray", look.gray);
      set("u_level", pulse);
      set("u_glitch", scene.glitch);
      set("u_seed", Math.floor(Math.random() * 1000));
      set("u_r", DISC * Math.min(width, height));
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    },

    dispose() {
      canvas.removeEventListener("webglcontextlost", onLost);
      canvas.removeEventListener("webglcontextrestored", onRestored);
      if (state) {
        gl.deleteBuffer(state.buffer);
        gl.deleteProgram(state.program);
        state = null;
      }
      gl.getExtension("WEBGL_lose_context")?.loseContext();
    },
  };
}
