'use strict';
/* Shared WebGL2 renderer: HDR target with multisampling, bloom, tone mapping, glowing ribbons, sprites, orbit tails, lit
   spacecraft and an Earth with a true Sun direction. No dependencies. Callers keep their 2D drawing as the fallback:
   Gpu3D.create() returns null when WebGL2 is missing. Units and axes are the caller's; the Earth has radius 1. */
(() => {
  // ---------------------------------------------------------------------------------------------- math (column-major)
  const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]], add = (a, b, k = 1) => [a[0] + b[0] * k, a[1] + b[1] * k, a[2] + b[2] * k];
  const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2], cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  const len = a => Math.hypot(a[0], a[1], a[2]), norm = a => { const l = len(a) || 1; return [a[0] / l, a[1] / l, a[2] / l]; };
  const mul = (a, b) => { const c = new Float32Array(16); for (let i = 0; i < 4; i++) for (let j = 0; j < 4; j++) for (let k = 0; k < 4; k++) c[i * 4 + j] += a[k * 4 + j] * b[i * 4 + k]; return c; };
  /* shiftX/shiftY move the optical centre, in half screens, so a panel can cover part of the picture. */
  const perspective = (fovy, aspect, near, far, shiftX = 0, shiftY = 0) => { const f = 1 / Math.tan(fovy / 2); return new Float32Array([f / aspect, 0, 0, 0, 0, f, 0, 0, -shiftX, -shiftY, (far + near) / (near - far), -1, 0, 0, 2 * far * near / (near - far), 0]); };
  function lookAt(eye, target, up) { const z = norm(sub(eye, target)); let x = cross(up, z); if (len(x) < 1e-6) x = cross([1, 0, 0], z); x = norm(x); const y = cross(z, x); return new Float32Array([x[0], y[0], z[0], 0, x[1], y[1], z[1], 0, x[2], y[2], z[2], 0, -dot(x, eye), -dot(y, eye), -dot(z, eye), 1]); }
  function project(m, p, w, h) { const x = m[0] * p[0] + m[4] * p[1] + m[8] * p[2] + m[12], y = m[1] * p[0] + m[5] * p[1] + m[9] * p[2] + m[13], q = m[3] * p[0] + m[7] * p[1] + m[11] * p[2] + m[15]; return q > 1e-6 ? [(x / q * .5 + .5) * w, (.5 - y / q * .5) * h, q] : null; }
  const rotation = (x, y, z, s = 1, p = [0, 0, 0]) => new Float32Array([x[0] * s, x[1] * s, x[2] * s, 0, y[0] * s, y[1] * s, y[2] * s, 0, z[0] * s, z[1] * s, z[2] * s, 0, p[0], p[1], p[2], 1]);

  // ---------------------------------------------------------------------------------------------- shaders
  const HEAD = '#version 300 es\nprecision highp float;\nfloat sq(float x){return x*x;}\n';
  const NOISE = `float hash(vec3 p){p=fract(p*.1031);p+=dot(p,p.zyx+31.32);return fract((p.x+p.y)*p.z);}
float noise(vec3 x){vec3 i=floor(x),f=fract(x);f=f*f*(3.-2.*f);return mix(mix(mix(hash(i),hash(i+vec3(1,0,0)),f.x),mix(hash(i+vec3(0,1,0)),hash(i+vec3(1,1,0)),f.x),f.y),mix(mix(hash(i+vec3(0,0,1)),hash(i+vec3(1,0,1)),f.x),mix(hash(i+vec3(0,1,1)),hash(i+vec3(1,1,1)),f.x),f.y),f.z);}
float fbm(vec3 p){float a=.5,s=0.;for(int i=0;i<5;i++){s+=a*noise(p);p=p*2.03+1.7;a*=.5;}return s;}\n`;
  const S = {};
  S.quad = `out vec2 uv;void main(){vec2 p=vec2((gl_VertexID<<1)&2,gl_VertexID&2);uv=p;gl_Position=vec4(p*2.-1.,1.,1.);}`;
  // background: Milky Way glow along the true galactic plane, or the daylit sky seen from the ground
  S.sky = [S.quad, `in vec2 uv;uniform mat4 u_inv;uniform vec3 u_eye,u_sun,u_up;uniform float u_day,u_galaxy;uniform vec3 u_low,u_high;out vec4 o;${NOISE}
void main(){vec4 q=u_inv*vec4(uv*2.-1.,1.,1.);vec3 d=normalize(q.xyz/q.w-u_eye);vec3 pole=vec3(-.8677,-.1981,.4560),core=vec3(-.0549,-.8734,-.4838);
float b=dot(d,pole),band=exp(-b*b*28.),n=fbm(d*5.),dust=smoothstep(.35,.75,fbm(d*9.+4.))*exp(-b*b*160.);float c=.35+.9*pow(max(dot(d,core),0.),3.);
vec3 col=mix(u_low,u_high,.5+.5*d.z)+u_galaxy*band*c*(.35+n)*(1.-.75*dust)*mix(vec3(.030,.038,.062),vec3(.075,.058,.045),pow(max(dot(d,core),0.),2.));
if(u_day>0.){float h=max(dot(d,u_up),0.),s=max(dot(d,u_sun),0.);vec3 air=mix(vec3(.42,.55,.72),vec3(.06,.17,.42),pow(h,.45))*(.25+.75*u_day)+vec3(1.,.55,.25)*pow(s,8.)*.35*(1.-u_day*.7);col=mix(col,air*.55,u_day);}
o=vec4(col,1.);}`];
  S.globe = [`layout(location=0)in vec3 a;uniform mat4 u_vp,u_model;out vec3 v_n;out vec3 v_w;void main(){v_n=a;vec4 w=u_model*vec4(a,1.);v_w=w.xyz;gl_Position=u_vp*w;}`,
    `in vec3 v_n;in vec3 v_w;uniform vec3 u_eye,u_sun,u_center;uniform mat4 u_model;uniform sampler2D u_land;uniform float u_time,u_has,u_grid,u_rim;uniform vec4 u_foot;uniform vec3 u_footColor;out vec4 o;${NOISE}
const float PI=3.14159265;
void main(){vec3 e=normalize(v_n),n=normalize(mat3(u_model)*e),v=normalize(u_eye-v_w);vec2 ll=vec2(atan(e.y,e.x)/(2.*PI)+.5,.5-asin(clamp(e.z,-1.,1.))/PI);
vec2 g=vec2(dFdx(ll.x),dFdy(ll.x));if(abs(g.x)>.5)g.x-=sign(g.x);if(abs(g.y)>.5)g.y-=sign(g.y);vec4 t=textureGrad(u_land,ll,vec2(g.x,dFdx(ll.y)),vec2(g.y,dFdy(ll.y)));
float land=t.r*u_has,coast=t.g*u_has,rough=fbm(e*14.),lat=abs(e.z);
vec3 ground=mix(mix(vec3(.050,.105,.050),vec3(.24,.19,.105),smoothstep(.35,.66,fbm(e*4.+2.))*(1.-smoothstep(.55,.8,lat))),vec3(.055,.085,.050),smoothstep(.55,.75,lat));
ground=mix(ground*(.6+.8*rough),vec3(.62,.68,.74),smoothstep(.90,.965,lat+.05*rough));vec3 sea=mix(vec3(.004,.022,.060),vec3(.010,.058,.105),fbm(e*3.));
float mu=dot(n,u_sun),day=smoothstep(-.10,.22,mu),dusk=exp(-sq((mu-.02)*9.));vec3 bump=normalize(n+land*(vec3(fbm(e*30.),fbm(e*30.+9.),fbm(e*30.+21.))-.5)*.5);
vec3 c=mix(sea,ground,land)*(max(dot(bump,u_sun),0.)*2.1+.02)*mix(vec3(1.),vec3(1.5,.75,.42),dusk*.7);
vec3 h=normalize(u_sun+v);c+=(1.-land)*day*vec3(1.,.86,.66)*(pow(max(dot(n,h),0.),320.)*.9+pow(max(dot(n,h),0.),26.)*.09);
c+=(1.-day)*(mix(vec3(.0015,.004,.010),vec3(.010,.016,.024),land)+coast*vec3(.05,.13,.20));c+=day*coast*vec3(.03,.05,.06);
float rim=pow(clamp(1.-dot(n,v),0.,1.),3.2);c+=u_rim*(rim*mix(vec3(.01,.03,.08),vec3(.18,.42,.95),day)*.85+rim*dusk*vec3(.55,.20,.05));
if(u_grid>0.){vec2 a=vec2(ll.x*24.,(ll.y-.5)*12.),w=vec2(length(g)*24.,fwidth(ll.y)*12.);vec2 l=1.-smoothstep(vec2(0.),w*1.3,abs(fract(a-.5)-.5));c+=u_grid*max(l.x*step(lat,.985),l.y)*vec3(.030,.060,.090);}
if(u_foot.w>0.){float q=acos(clamp(dot(n,u_foot.xyz),-1.,1.)),r=q/u_foot.w;float edge=exp(-sq((r-1.)*u_foot.w*110.));float wave=r<1.?pow(clamp(.5+.5*sin(q*90.-u_time*4.),0.,1.),10.)*(1.-r)*.4*smoothstep(.3,2.,length(u_eye-v_w)):0.;c+=u_footColor*(edge*.9+(r<1.?.035:0.)+wave*.22);}
o=vec4(c,1.);}`];
  // analytic limb: brightness from how close the view ray passes to the surface
  S.air = [`layout(location=0)in vec3 a;uniform mat4 u_vp;uniform vec3 u_center;out vec3 v_w;void main(){v_w=u_center+a*1.16;gl_Position=u_vp*vec4(v_w,1.);}`,
    `in vec3 v_w;uniform vec3 u_eye,u_sun,u_center;out vec4 o;void main(){vec3 d=normalize(v_w-u_eye),q=u_center-u_eye;float t=dot(q,d);vec3 p=u_eye+d*max(t,0.)-u_center;float r=length(p);
float k=exp(-max(r-1.,0.)*46.)*smoothstep(1.16,1.05,r);float mu=dot(p/max(r,.001),u_sun),day=smoothstep(-.22,.25,mu),dusk=exp(-sq((mu+.02)*6.));
o=vec4(k*(day*vec3(.16,.42,1.)*1.25+dusk*vec3(.95,.38,.12)*.55+vec3(.004,.012,.03)),0.);}`];
  // aurora curtains: a ring around each geomagnetic pole; brightness and size come from the caller's Kp
  S.aurora = [`uniform mat4 u_vp,u_model;uniform vec3 u_pole;uniform float u_angle,u_time;out float v_h;out float v_a;out vec3 v_n;void main(){int i=gl_VertexID/2;float a=float(i)/180.*6.2831853;v_h=float(gl_VertexID&1);v_a=a;
vec3 z=u_pole,x=normalize(cross(vec3(0,0,1),z)),y=cross(z,x);float w=u_angle+.018*sin(a*3.+u_time*.21)+.011*sin(a*7.-u_time*.33);vec3 d=z*cos(w)+(x*cos(a)+y*sin(a))*sin(w);v_n=normalize(mat3(u_model)*d);gl_Position=u_vp*u_model*vec4(d*(1.014+.045*v_h),1.);}`,
    `in float v_h;in float v_a;in vec3 v_n;uniform float u_time,u_strength;uniform vec3 u_sun;out vec4 o;${NOISE}
void main(){float y=clamp(v_h,0.,1.);float ray=pow(noise(vec3(cos(v_a)*26.,sin(v_a)*26.,u_time*.5)),2.)*1.7+.25*noise(vec3(v_a*60.,u_time*1.7,3.));float body=smoothstep(0.,.10,y)*pow(1.-y,1.5);float night=1.-smoothstep(-.18,.12,dot(v_n,u_sun));
o=vec4(mix(vec3(.10,1.,.42),vec3(.62,.16,.85),smoothstep(.25,.95,y))*ray*body*night*u_strength,0.);}`];
  S.ribbon = [`layout(location=0)in vec4 a0;layout(location=1)in vec4 c0;layout(location=2)in vec4 a1;layout(location=3)in vec4 c1;uniform mat4 u_vp;uniform vec2 u_size;uniform float u_width;out vec4 v_c;out float v_x;out float v_s;
void main(){vec4 p=u_vp*vec4(a0.xyz,1.),q=u_vp*vec4(a1.xyz,1.);float e=float(gl_VertexID>>1),s=float(gl_VertexID&1)*2.-1.;const float N=1e-4;
if(c0.a<0.||c1.a<0.||(p.w<N&&q.w<N)){gl_Position=vec4(2.,2.,2.,1.);return;}if(p.w<N)p=mix(q,p,(q.w-N)/(q.w-p.w));if(q.w<N)q=mix(p,q,(p.w-N)/(p.w-q.w));
vec2 d=(q.xy/q.w-p.xy/p.w)*u_size;float l=length(d);d=l>1e-5?d/l:vec2(1,0);vec4 r=mix(p,q,e);r.xy+=vec2(-d.y,d.x)*s*u_width/u_size*r.w;gl_Position=r;v_c=mix(c0,c1,e);v_x=s;v_s=mix(a0.w,a1.w,e);}`,
    `in vec4 v_c;in float v_x;in float v_s;uniform float u_gain,u_flow,u_time,u_core;out vec4 o;void main(){float d=abs(v_x),a=exp(-d*d*u_core)*(1.-smoothstep(.8,1.,d));float f=u_flow>0.?.35+1.9*pow(clamp(.5+.5*sin((v_s-u_time*.35)*u_flow),0.,1.),14.):1.;o=vec4(v_c.rgb*v_c.a*a*u_gain*f,0.);}`];
  // sprites move on the GPU between two propagated positions
  S.point = [`layout(location=0)in vec4 a;layout(location=1)in vec4 c;layout(location=2)in vec3 b;uniform mat4 u_vp;uniform float u_mix,u_dpr,u_scale;out vec4 v_c;void main(){gl_Position=u_vp*vec4(mix(a.xyz,b,u_mix),1.);gl_PointSize=a.w*u_dpr*u_scale;v_c=c;if(c.a<=0.)gl_Position=vec4(2.,2.,2.,1.);}`,
    `in vec4 v_c;uniform float u_gain,u_spike;out vec4 o;void main(){vec2 p=gl_PointCoord*2.-1.;float r=dot(p,p);if(r>1.)discard;float k=exp(-r*22.)*2.2+exp(-r*5.)*.32*(1.-r);if(u_spike>0.)k+=u_spike*(exp(-abs(p.x)*26.-abs(p.y)*2.6)+exp(-abs(p.y)*26.-abs(p.x)*2.6))*(1.-r);o=vec4((v_c.rgb*k+vec3(.9)*exp(-r*70.))*v_c.a*u_gain,0.);}`];
  // the arc a satellite has just flown, from position and orbit normal (good for near-circular orbits)
  S.tail = [`layout(location=0)in vec4 a;layout(location=1)in vec4 c;layout(location=2)in vec3 b;layout(location=3)in vec3 h;uniform mat4 u_vp;uniform float u_mix,u_arc;uniform int u_steps;out vec4 v_c;void main(){vec3 p=mix(a.xyz,b,u_mix);float k=float(gl_VertexID)/float(u_steps),w=-k*u_arc;vec3 q=p*cos(w)+cross(h,p)*sin(w);gl_Position=u_vp*vec4(q,1.);float f=u_arc>6.?.5:pow(clamp(1.-k,0.,1.),1.6);v_c=vec4(c.rgb,c.a*f);if(c.a<=0.||(u_arc>6.&&h.x>5.))gl_Position=vec4(2.,2.,2.,1.);}`,
    `in vec4 v_c;uniform float u_gain;out vec4 o;void main(){o=vec4(v_c.rgb*v_c.a*u_gain,0.);}`];
  S.craft = [`layout(location=0)in vec3 a;layout(location=1)in vec3 n;layout(location=2)in vec3 c;layout(location=3)in vec3 m;uniform mat4 u_vp,u_model;out vec3 v_w,v_n,v_c,v_m,v_l;void main(){vec4 w=u_model*vec4(a,1.);v_w=w.xyz;v_l=a;v_n=normalize(mat3(u_model)*n);v_c=c;v_m=m;gl_Position=u_vp*w;}`,
    `in vec3 v_w,v_n,v_c,v_m,v_l;uniform vec3 u_eye,u_sun,u_down;uniform float u_light;out vec4 o;${NOISE}
void main(){vec3 n=normalize(v_n),v=normalize(u_eye-v_w),base=v_c;float metal=.55,rough=.42;vec2 uv=v_m.xy;
if(v_m.z>.5&&v_m.z<1.5){vec2 w=fwidth(uv)*1.2+.012,q=abs(fract(uv)-.5);float line=max(smoothstep(.5-w.x-.02,.5-.01,q.x),smoothstep(.5-w.y-.02,.5-.01,q.y));float id=hash(vec3(floor(uv),2.));vec2 z=fract(uv*vec2(1.,6.));base=mix(mix(vec3(.010,.022,.085),vec3(.022,.050,.170),id),vec3(.42,.47,.54),line*.8)+vec3(.05)*smoothstep(.92,1.,z.y)*(1.-line);metal=.25;rough=.16;}
else if(v_m.z>1.5&&v_m.z<2.5){vec3 k=v_l*42.;n=normalize(n+(vec3(noise(k),noise(k+7.),noise(k+13.))-.5)*.85);base=vec3(.95,.62,.20);metal=.95;rough=.24;}
vec3 l=u_sun,h=normalize(l+v),r=reflect(-v,n);float nl=max(dot(n,l),0.),nh=max(dot(n,h),0.),nv=max(dot(n,v),.001),a=rough*rough,d=nh*nh*(a*a-1.)+1.,D=a*a/(3.14159*d*d);vec3 F0=mix(vec3(.04),base,metal),F=F0+(1.-F0)*pow(clamp(1.-dot(h,v),0.,1.),5.);float G=nl/(nl*(1.-a*.5)+a*.5+.001)*nv/(nv*(1.-a*.5)+a*.5+.001);
vec3 sun=vec3(3.3,3.1,2.85)*u_light;vec3 c=(base*(1.-metal)/3.14159*2.4+D*F*G/(4.*nv+.05))*nl*sun;
float earth=max(dot(n,u_down),0.),er=smoothstep(-.1,.55,dot(r,u_down));vec3 glow=vec3(.10,.22,.42)*(.25+.75*u_light);c+=base*(1.-metal*.5)*(glow*earth*.75+vec3(.030,.036,.050))+F0*glow*er*.9*(1.-rough)+F0*vec3(.05,.06,.08);c+=pow(clamp(1.-nv,0.,1.),4.)*vec3(.10,.16,.24)*.5;o=vec4(c,1.);}`];
  S.down = [S.quad, `in vec2 uv;uniform sampler2D u_tex;uniform vec2 u_px;uniform float u_first;out vec4 o;vec3 g(vec2 d){vec3 c=texture(u_tex,uv+d*u_px).rgb;return c.r+c.g+c.b<1e6?clamp(c,0.,40.):vec3(0.);}   // one bad pixel must not spread
void main(){vec3 c=g(vec2(0))*4.+g(vec2(1,1))+g(vec2(-1,1))+g(vec2(1,-1))+g(vec2(-1,-1));c/=8.;if(u_first>0.){float l=max(max(c.r,c.g),c.b);c*=smoothstep(.55,1.6,l);}o=vec4(c,1.);}`];
  S.up = [S.quad, `in vec2 uv;uniform sampler2D u_tex;uniform vec2 u_px;out vec4 o;vec3 g(vec2 d){return texture(u_tex,uv+d*u_px).rgb;}
void main(){o=vec4((g(vec2(-2,0))+g(vec2(2,0))+g(vec2(0,2))+g(vec2(0,-2))+2.*(g(vec2(-1,1))+g(vec2(1,1))+g(vec2(1,-1))+g(vec2(-1,-1))))/12.,1.);}`];
  S.final = [S.quad, `in vec2 uv;uniform sampler2D u_tex,u_bloom;uniform float u_exposure,u_strength,u_vignette;out vec4 o;float hash(vec2 p){return fract(sin(dot(p,vec2(12.9898,78.233)))*43758.5453);}
void main(){vec3 c=(texture(u_tex,uv).rgb+texture(u_bloom,uv).rgb*u_strength)*u_exposure;c=clamp((c*(2.51*c+.03))/(c*(2.43*c+.59)+.14),0.,1.);c=pow(c,vec3(1./2.2));c*=1.-u_vignette*pow(length(uv-.5)*1.25,2.6);o=vec4(c+(hash(gl_FragCoord.xy)-.5)/255.,1.);}`];

  // ---------------------------------------------------------------------------------------------- renderer
  function create(canvas, {samples = 4, preserve = false} = {}) {
    let gl = null; try { gl = canvas.getContext('webgl2', {antialias: false, alpha: false, depth: false, preserveDrawingBuffer: preserve, powerPreference: 'high-performance'}); } catch { gl = null; }
    if (!gl) return null;
    const hdr = !!gl.getExtension('EXT_color_buffer_float'), format = hdr ? gl.RGBA16F : gl.RGBA8, type = hdr ? gl.HALF_FLOAT : gl.UNSIGNED_BYTE, multi = Math.min(samples, gl.getParameter(gl.MAX_SAMPLES));
    const programs = {}, empty = gl.createVertexArray(); let size = null, chain = [], ms = null, sphere = null, frame = null, vp = null, eye = [0, 0, 0];
    function program(name) {
      if (programs[name]) return programs[name]; const p = gl.createProgram();
      S[name].forEach((text, i) => { const s = gl.createShader(i ? gl.FRAGMENT_SHADER : gl.VERTEX_SHADER); gl.shaderSource(s, HEAD + text); gl.compileShader(s); if (!gl.getShaderParameter(s, gl.COMPILE_STATUS) && !gl.isContextLost()) throw Error(name + ': ' + gl.getShaderInfoLog(s)); gl.attachShader(p, s); });
      gl.linkProgram(p); if (!gl.getProgramParameter(p, gl.LINK_STATUS) && !gl.isContextLost()) throw Error(name + ': ' + gl.getProgramInfoLog(p));
      const u = {}, n = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS) || 0; for (let i = 0; i < n; i++) { const a = gl.getActiveUniform(p, i); u[a.name] = [gl.getUniformLocation(p, a.name), a.type]; }
      return programs[name] = {p, u};
    }
    function use(name, values) {
      const {p, u} = program(name); gl.useProgram(p); let unit = 0;
      for (const [k, v] of Object.entries(values)) { const q = u[k]; if (!q) continue; const [at, t] = q;
        if (t === gl.FLOAT) gl.uniform1f(at, v); else if (t === gl.FLOAT_VEC2) gl.uniform2fv(at, v); else if (t === gl.FLOAT_VEC3) gl.uniform3fv(at, v); else if (t === gl.FLOAT_VEC4) gl.uniform4fv(at, v); else if (t === gl.FLOAT_MAT4) gl.uniformMatrix4fv(at, false, v); else if (t === gl.INT) gl.uniform1i(at, v); else if (t === gl.SAMPLER_2D) { gl.activeTexture(gl.TEXTURE0 + unit); gl.bindTexture(gl.TEXTURE_2D, v); gl.uniform1i(at, unit++); } }
    }
    function texture(w, h) { const t = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, t); gl.texImage2D(gl.TEXTURE_2D, 0, format, w, h, 0, gl.RGBA, type, null); for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v); const f = gl.createFramebuffer(); gl.bindFramebuffer(gl.FRAMEBUFFER, f); gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, t, 0); return {t, f, w, h}; }
    function release() { for (const c of chain) { gl.deleteTexture(c.t); gl.deleteFramebuffer(c.f); } if (ms) { gl.deleteFramebuffer(ms.f); gl.deleteRenderbuffer(ms.c); gl.deleteRenderbuffer(ms.d); } chain = []; ms = null; }
    function resize(w, h) {
      if (size && size[0] === w && size[1] === h) return; release(); size = [w, h]; canvas.width = w; canvas.height = h; chain = [texture(w, h)];
      for (let i = 0, a = w, b = h; i < 5 && Math.min(a, b) > 16; i++) { a = Math.max(1, a >> 1); b = Math.max(1, b >> 1); chain.push(texture(a, b)); }
      ms = {f: gl.createFramebuffer(), c: gl.createRenderbuffer(), d: gl.createRenderbuffer()}; gl.bindFramebuffer(gl.FRAMEBUFFER, ms.f);
      gl.bindRenderbuffer(gl.RENDERBUFFER, ms.c); gl.renderbufferStorageMultisample(gl.RENDERBUFFER, multi, format, w, h); gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.RENDERBUFFER, ms.c);
      gl.bindRenderbuffer(gl.RENDERBUFFER, ms.d); gl.renderbufferStorageMultisample(gl.RENDERBUFFER, multi, gl.DEPTH_COMPONENT24, w, h); gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, ms.d);
    }
    /* layout: [location, components, offset(floats), divisor]; stride in floats */
    function mesh(layout, stride, data, dynamic = false, views = 1) {
      const vao = gl.createVertexArray(), vbo = gl.createBuffer(); let count = 0, capacity = 0; gl.bindVertexArray(vao); gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
      for (const [loc, n, off, div] of layout) { gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, n, gl.FLOAT, false, stride * 4, off * 4); if (div) gl.vertexAttribDivisor(loc, div); }
      const handle = {vao, get count() { return Math.max(0, count - views + 1); }, set(values) { gl.bindBuffer(gl.ARRAY_BUFFER, vbo); if (values.length > capacity) { gl.bufferData(gl.ARRAY_BUFFER, values, dynamic ? gl.DYNAMIC_DRAW : gl.STATIC_DRAW); capacity = values.length; } else gl.bufferSubData(gl.ARRAY_BUFFER, 0, values); count = values.length / stride; return handle; }, free() { gl.deleteBuffer(vbo); gl.deleteVertexArray(vao); }};
      return data ? handle.set(data) : handle;
    }
    const glow = () => { gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE); gl.depthMask(false); }, solid = () => { gl.disable(gl.BLEND); gl.depthMask(true); };
    function ball() { if (sphere) return sphere; const rows = 96, cols = 192, v = [], at = (i, j) => { const la = Math.PI * (i / rows - .5), lo = 2 * Math.PI * j / cols; return [Math.cos(la) * Math.cos(lo), Math.cos(la) * Math.sin(lo), Math.sin(la)]; }; for (let i = 0; i < rows; i++) for (let j = 0; j < cols; j++) { const [a, b, c, d] = [at(i, j), at(i, j + 1), at(i + 1, j + 1), at(i + 1, j)]; v.push(...a, ...b, ...c, ...a, ...c, ...d); } return sphere = mesh([[0, 3, 0]], 3, new Float32Array(v)); }
    const api = {
      gl, hdr, canvas,
      begin(w, h, view, projection, position) { resize(w, h); vp = mul(projection, view); eye = position; frame = {w, h}; gl.bindFramebuffer(gl.FRAMEBUFFER, ms.f); gl.viewport(0, 0, w, h); gl.depthMask(true); gl.clearColor(0, 0, 0, 1); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT); gl.enable(gl.DEPTH_TEST); gl.depthFunc(gl.LEQUAL); gl.disable(gl.CULL_FACE); return vp; },
      sky({sun = [1, 0, 0], up = [0, 0, 1], day = 0, galaxy = 1, low = [.0012, .0025, .006], high = [.0008, .0015, .004]} = {}) { solid(); gl.depthMask(false); gl.disable(gl.DEPTH_TEST); gl.bindVertexArray(empty); use('sky', {u_inv: invert(vp), u_eye: eye, u_sun: sun, u_up: up, u_day: day, u_galaxy: galaxy, u_low: low, u_high: high}); gl.drawArrays(gl.TRIANGLES, 0, 3); gl.enable(gl.DEPTH_TEST); },
      globe({model = rotation([1, 0, 0], [0, 1, 0], [0, 0, 1]), sun, land = null, time = 0, grid = 0, foot = null, footColor = [.3, .8, 1], air = true, rim = 1}) {
        const b = ball(), center = [model[12], model[13], model[14]]; solid(); gl.bindVertexArray(b.vao); use('globe', {u_vp: vp, u_model: model, u_eye: eye, u_sun: sun, u_center: center, u_land: land || blank(), u_has: land ? 1 : 0, u_time: time, u_grid: grid, u_rim: rim, u_foot: foot ? [...foot.dir, foot.angle] : [0, 0, 1, 0], u_footColor: footColor}); gl.drawArrays(gl.TRIANGLES, 0, b.count);
        if (air) { glow(); use('air', {u_vp: vp, u_eye: eye, u_sun: sun, u_center: center}); gl.enable(gl.CULL_FACE); gl.cullFace(gl.FRONT); gl.drawArrays(gl.TRIANGLES, 0, b.count); gl.disable(gl.CULL_FACE); }
      },
      aurora({model, pole, angle, strength, sun, time}) { glow(); gl.bindVertexArray(empty); use('aurora', {u_vp: vp, u_model: model, u_pole: pole, u_angle: angle, u_strength: strength, u_sun: sun, u_time: time}); gl.drawArrays(gl.TRIANGLE_STRIP, 0, 362); },
      /* ribbon vertices: x y z s r g b a; an alpha below zero breaks the line */
      ribbon: data => mesh([[0, 4, 0, 1], [1, 4, 4, 1], [2, 4, 8, 1], [3, 4, 12, 1]], 8, data, true, 2),
      drawRibbon(r, {width = 3, gain = 1, flow = 0, time = 0, core = 5, through = false} = {}) { if (r.count < 1) return; glow(); if (through) gl.disable(gl.DEPTH_TEST); gl.bindVertexArray(r.vao); use('ribbon', {u_vp: vp, u_size: [frame.w / 2, frame.h / 2], u_width: width / 2, u_gain: gain, u_flow: flow, u_time: time, u_core: core}); gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, r.count); if (through) gl.enable(gl.DEPTH_TEST); },
      /* sprites: x y z size r g b a | x y z at the next step | orbit normal */
      points: data => mesh([[0, 4, 0], [1, 4, 4], [2, 3, 8]], 14, data, true),
      drawPoints(p, {mix = 0, dpr = 1, scale = 1, gain = 1, spike = 0, through = false} = {}) { if (!p.count) return; glow(); if (through) gl.disable(gl.DEPTH_TEST); gl.bindVertexArray(p.vao); use('point', {u_vp: vp, u_mix: mix, u_dpr: dpr, u_scale: scale, u_gain: gain, u_spike: spike}); gl.drawArrays(gl.POINTS, 0, p.count); if (through) gl.enable(gl.DEPTH_TEST); },
      tails: data => mesh([[0, 4, 0, 1], [1, 4, 4, 1], [2, 3, 8, 1], [3, 3, 11, 1]], 14, data, true),
      drawTails(p, {mix = 0, arc = .4, steps = 24, gain = 1} = {}) { if (!p.count) return; glow(); gl.bindVertexArray(p.vao); use('tail', {u_vp: vp, u_mix: mix, u_arc: arc, u_steps: steps, u_gain: gain}); gl.drawArraysInstanced(gl.LINE_STRIP, 0, steps + 1, p.count); },
      craft: data => mesh([[0, 3, 0], [1, 3, 3], [2, 3, 6], [3, 3, 9]], 12, data),
      drawCraft(m, {model, sun, down, light = 1}) { solid(); gl.bindVertexArray(m.vao); use('craft', {u_vp: vp, u_model: model, u_eye: eye, u_sun: sun, u_down: down, u_light: light}); gl.drawArrays(gl.TRIANGLES, 0, m.count); },
      landTexture(source) { const t = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, t); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, source); gl.generateMipmap(gl.TEXTURE_2D); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.REPEAT); const a = gl.getExtension('EXT_texture_filter_anisotropic'); if (a) gl.texParameterf(gl.TEXTURE_2D, a.TEXTURE_MAX_ANISOTROPY_EXT, 8); return t; },
      end({exposure = 1.1, bloom = .55, vignette = .35} = {}) {
        const quad = () => gl.drawArrays(gl.TRIANGLES, 0, 3), [main] = chain; gl.bindFramebuffer(gl.READ_FRAMEBUFFER, ms.f); gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, main.f); gl.blitFramebuffer(0, 0, frame.w, frame.h, 0, 0, frame.w, frame.h, gl.COLOR_BUFFER_BIT, gl.NEAREST);
        gl.disable(gl.DEPTH_TEST); gl.disable(gl.BLEND); gl.depthMask(false); gl.bindVertexArray(empty);
        for (let i = 1; i < chain.length; i++) { gl.bindFramebuffer(gl.FRAMEBUFFER, chain[i].f); gl.viewport(0, 0, chain[i].w, chain[i].h); use('down', {u_tex: chain[i - 1].t, u_px: [1 / chain[i - 1].w, 1 / chain[i - 1].h], u_first: i === 1 ? 1 : 0}); quad(); }
        gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE);
        for (let i = chain.length - 2; i > 0; i--) { gl.bindFramebuffer(gl.FRAMEBUFFER, chain[i].f); gl.viewport(0, 0, chain[i].w, chain[i].h); use('up', {u_tex: chain[i + 1].t, u_px: [1 / chain[i + 1].w, 1 / chain[i + 1].h]}); quad(); }
        gl.disable(gl.BLEND); gl.bindFramebuffer(gl.FRAMEBUFFER, null); gl.viewport(0, 0, frame.w, frame.h); use('final', {u_tex: main.t, u_bloom: (chain[1] || main).t, u_exposure: exposure, u_strength: chain[1] ? bloom / 2 : 0, u_vignette: vignette}); quad(); gl.enable(gl.DEPTH_TEST);
      },
      dispose() { release(); gl.getExtension('WEBGL_lose_context')?.loseContext(); }
    };
    let none = null; const blank = () => none || (none = api.landTexture(new ImageData(1, 1)));
    return api;
  }
  function invert(m) { const o = new Float32Array(16), [a, b, c, d, e, f, g, h, i, j, k, l, n, p, q, r] = m, A = a * f - b * e, B = a * g - c * e, C = a * h - d * e, D = b * g - c * f, E = b * h - d * f, F = c * h - d * g, G = i * p - j * n, H = i * q - k * n, I = i * r - l * n, J = j * q - k * p, K = j * r - l * p, L = k * r - l * q, t = 1 / (A * L - B * K + C * J + D * I - E * H + F * G);
    o.set([(f * L - g * K + h * J) * t, (c * K - b * L - d * J) * t, (p * F - q * E + r * D) * t, (k * E - j * F - l * D) * t, (g * I - e * L - h * H) * t, (a * L - c * I + d * H) * t, (q * C - n * F - r * B) * t, (i * F - k * C + l * B) * t, (e * K - f * I + h * G) * t, (b * I - a * K - d * G) * t, (n * E - p * C + r * A) * t, (j * C - i * E - l * A) * t, (f * H - e * J - g * G) * t, (a * J - b * H + c * G) * t, (p * B - n * D - q * A) * t, (i * D - j * B + k * A) * t]); return o; }

  // ---------------------------------------------------------------------------------------------- shared content
  /* Red: land. Green: coastline. Natural Earth polygons on an equirectangular map. */
  function landCanvas(land, width = 4096) {
    const c = document.createElement('canvas'), h = width / 2, x = c.getContext('2d'); c.width = width; c.height = h; x.fillStyle = '#000'; x.fillRect(0, 0, width, h);
    const trace = ring => ring.forEach(([lo, la], i) => { const X = (lo + 180) / 360 * width, Y = (90 - la) / 180 * h; if (i) x.lineTo(X, Y); else x.moveTo(X, Y); });
    x.fillStyle = '#f00'; for (const poly of land.polygons) { x.beginPath(); for (const ring of poly) { trace(ring); x.closePath(); } x.fill('evenodd'); }
    x.globalCompositeOperation = 'lighter'; x.strokeStyle = '#0f0'; x.lineWidth = width / 1700; x.lineJoin = 'round';
    for (const poly of land.polygons) for (const ring of poly) { x.beginPath(); let last = null; for (const [lo, la] of ring) { const X = (lo + 180) / 360 * width, Y = (90 - la) / 180 * h, edge = Math.abs(Math.abs(lo) - 180) < .01 || la < -89.9; if (last && !(edge && last)) x.lineTo(X, Y); else x.moveTo(X, Y); last = !edge; } x.stroke(); }
    return c;
  }
  const FACES = [[0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1], [2, 3, 7, 6], [0, 2, 6, 4], [1, 5, 7, 3]], KIND = {panel: 1, foil: 2};
  /* Vertex data of a generic spacecraft, scaled so that its largest half-extent is 1. */
  function craftData(cls, data) {
    const model = data.classes[cls]; let extent = 1e-6; for (const p of model.parts) for (let a = 0; a < 3; a++) extent = Math.max(extent, Math.abs(p.c[a]) + p.s[a] / 2);
    const out = []; for (const p of model.parts) {
      const hex = parseInt((data.materials[p.m] || '#b9c3ce').slice(1), 16), color = [hex >> 16, hex >> 8 & 255, hex & 255].map(v => (v / 255) ** 2.2), v = [];
      for (let i = 0; i < 8; i++) v.push([0, 1, 2].map(a => (p.c[a] + (i >> a & 1 ? .5 : -.5) * p.s[a]) / extent));
      for (const f of FACES) { const q = f.map(i => v[i]), n = norm(cross(sub(q[1], q[0]), sub(q[3], q[0]))), mid = [0, 1, 2].map(a => (q[0][a] + q[2][a]) / 2 - p.c[a] / extent), s = dot(n, mid) < 0 ? -1 : 1, U = len(sub(q[1], q[0])), W = len(sub(q[3], q[0])), nu = Math.max(1, Math.round(U / .11)), nv = Math.max(1, Math.round(W / .11)), uv = [[0, 0], [nu, 0], [nu, nv], [0, nv]];
        for (const i of [0, 1, 2, 0, 2, 3]) out.push(...q[i], n[0] * s, n[1] * s, n[2] * s, ...color, ...uv[i], Math.min(U, W) > .02 ? KIND[p.m] || 0 : 0); }
    }
    return new Float32Array(out);
  }
  let studio;                     // one hidden context for every large spacecraft picture, so pages stay below the browser's limit
  function spacecraft(cls, data, width, height, yaw, pitch) {
    if (studio === undefined) { studio = null; try { const canvas = document.createElement('canvas'), r = create(canvas, {preserve: true}); if (r) { studio = {r, canvas, meshes: new Map(), stars: r.points(starSprites(null, 900))}; canvas.addEventListener('webglcontextlost', e => { e.preventDefault(); studio = null; }); canvas.addEventListener('webglcontextrestored', () => { studio = undefined; }); } } catch (error) { console.warn('Spacecraft renderer unavailable:', error.message); studio = null; } }
    if (!studio || !data?.classes[cls]) return null;
    const {r, canvas, meshes, stars} = studio; if (!meshes.has(cls)) meshes.set(cls, r.craft(craftData(cls, data)));
    const back = 2.9, p = Math.max(-1.35, Math.min(1.35, pitch)), eye = [-Math.sin(yaw) * Math.cos(p) * back, -Math.cos(yaw) * Math.cos(p) * back, Math.sin(p) * back], sun = norm([-.55 * Math.cos(yaw) - .7 * Math.sin(yaw), .55 * Math.sin(yaw) - .7 * Math.cos(yaw), .55]);
    r.begin(width, height, lookAt(eye, [0, 0, 0], [0, 0, 1]), perspective(.62, width / height, .05, 400), eye); r.sky({sun}); r.drawPoints(stars, {dpr: Math.max(1, height / 300), gain: .8});
    const s = 90, m = rotation([.36, .93, 0], [-.93, .36, 0], [0, 0, 1], s, [0, 0, -s - 7]);
    r.globe({model: m, sun, air: false, rim: .3});     // the limb shader works in Earth radii, so it is left out behind a unit-size model
    r.drawCraft(meshes.get(cls), {model: rotation([1, 0, 0], [0, 1, 0], [0, 0, 1]), sun, down: [0, 0, -1]}); r.end({exposure: 1.05, bloom: .5}); return canvas;
  }
  /* Sprites far away on the sky: catalogue stars, or a plain scatter when only a backdrop is wanted. */
  function starSprites(stars, scatter = 0, distance = 60) {
    const out = [], push = (d, size, c, a) => out.push(d[0] * distance, d[1] * distance, d[2] * distance, size, ...c, a, d[0] * distance, d[1] * distance, d[2] * distance, 0, 0, 0); let seed = 7; const rnd = () => (seed = seed * 16807 % 2147483647) / 2147483647;
    for (const s of stars || []) push(s.dir, 3 + 2.6 * Math.max(0, 3.6 - s.mag), s.color || [.85, .92, 1], Math.min(1, .28 * 10 ** (.16 * (3.5 - s.mag))));
    for (let i = 0; i < scatter; i++) { const z = rnd() * 2 - 1, a = rnd() * 6.2832, q = Math.sqrt(1 - z * z); push([q * Math.cos(a), q * Math.sin(a), z], 2 + rnd() * 2.2, [.8 + .2 * rnd(), .88, 1], .12 + .4 * rnd() ** 3); }
    return new Float32Array(out);
  }
  globalThis.Gpu3D = {create, landCanvas, craftData, spacecraft, starSprites, math: {sub, add, dot, cross, len, norm, mul, perspective, lookAt, project, rotation, invert}};
})();
