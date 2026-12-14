/* Pure WGS84 / ENU / perspective / Fresnel geometry. Metres and radians. */
'use strict';
(()=>{
 const A=6378137,B=6356752.314245,E2=1-B*B/(A*A),D=Math.PI/180;
 const dot=(a,b)=>a.reduce((v,x,i)=>v+x*b[i],0),add=(a,b)=>a.map((x,i)=>x+b[i]),scale=(a,s)=>a.map(x=>x*s);
 function geodetic(lat,lon,height=0){const s=Math.sin(lat),c=Math.cos(lat),n=A/Math.sqrt(1-E2*s*s);return [(n+height)*c*Math.cos(lon),(n+height)*c*Math.sin(lon),(n*(1-E2)+height)*s];}
 function fromECEF(p){const [x,y,z]=p,r=Math.hypot(x,y);if(r<1e-8)return {lat:Math.sign(z)*Math.PI/2,lon:0,height:Math.abs(z)-B};let lat=Math.atan2(z,r*(1-E2));for(let i=0;i<8;i++){const s=Math.sin(lat),n=A/Math.sqrt(1-E2*s*s);lat=Math.atan2(z+E2*n*s,r);}const s=Math.sin(lat),c=Math.cos(lat);return {lat,lon:Math.atan2(y,x),height:r*c+z*s-A*Math.sqrt(1-E2*s*s)};}
 function frame(lat,lon,height=0){return {lat,lon,height,origin:geodetic(lat,lon,height),east:[-Math.sin(lon),Math.cos(lon),0],north:[-Math.sin(lat)*Math.cos(lon),-Math.sin(lat)*Math.sin(lon),Math.cos(lat)],up:[Math.cos(lat)*Math.cos(lon),Math.cos(lat)*Math.sin(lon),Math.sin(lat)]};}
 const direction=(az,el)=>[Math.sin(az)*Math.cos(el),Math.cos(az)*Math.cos(el),Math.sin(el)];
 const enuVector=(v,f)=>[dot(v,f.east),dot(v,f.north),dot(v,f.up)];
 const earthVector=(v,f)=>[0,1,2].map(i=>v[0]*f.east[i]+v[1]*f.north[i]+v[2]*f.up[i]);
 const toENU=(p,f)=>enuVector(p.map((x,i)=>x-f.origin[i]),f);
 const toECEF=(p,f)=>add(f.origin,earthVector(p,f));
 function shellDistance(origin,unit,height,maxDistance=1e9){const h0=fromECEF(origin).height;if(h0>=height)return null;let low=0,high=Math.min(maxDistance,Math.max(100,height-h0));const altitude=d=>fromECEF(add(origin,scale(unit,d))).height;while(high<maxDistance&&altitude(high)<height)high=Math.min(maxDistance,high*2);if(altitude(high)<height)return null;for(let i=0;i<45;i++){const mid=(low+high)/2;if(altitude(mid)<height)low=mid;else high=mid;}return (low+high)/2;}
 function blocked(origin,target){const u=[origin[0]/A,origin[1]/A,origin[2]/B],v=target.map((x,i)=>(x-origin[i])/(i===2?B:A)),length=dot(v,v);if(length===0)return false;const t=Math.max(0,Math.min(1,-dot(u,v)/length)),p=add(u,scale(v,t));return dot(p,p)<1-1e-10;}
 function fresnel(wavelength,along,total){return wavelength>0&&total>0&&along>=0&&along<=total?Math.sqrt(wavelength*along*(total-along)/total):null;}
 function fresnelMesh(az,el,total,wavelength,length=total,widthScale=1){if(!(total>0&&length>0&&wavelength>0&&widthScale>0))return null;const u=direction(az,el),v=[Math.cos(az),-Math.sin(az),0],w=[-Math.sin(el)*Math.sin(az),-Math.sin(el)*Math.cos(az),Math.cos(el)],rows=[];length=Math.min(length,total);for(let i=0;i<=48;i++){const s=length*i/48,r=fresnel(wavelength,s,total)*widthScale;rows.push(Array.from({length:33},(_,j)=>u.map((x,k)=>s*x+r*(v[k]*Math.cos(j*2*Math.PI/32)+w[k]*Math.sin(j*2*Math.PI/32)))));}return rows;}
 function displayPoint(p,f,nonlinear=false){if(!nonlinear)return toENU(p,f).map(x=>x/1000);const warp=p=>{const g=fromECEF(p);return geodetic(g.lat,g.lon,200000*Math.asinh(g.height/50000));},origin=warp(f.origin);return enuVector(warp(p).map((x,i)=>x-origin[i]),f).map(x=>x/1000);}
 function camera(heading,pitch,width,height,fov){return {forward:direction(heading,pitch),right:[Math.cos(heading),-Math.sin(heading),0],up:[-Math.sin(heading)*Math.sin(pitch),-Math.cos(heading)*Math.sin(pitch),Math.cos(pitch)],width,height,focal:width/(2*Math.tan(fov/2))};}
 const cameraPoint=(p,c)=>[dot(p,c.right),dot(p,c.up),dot(p,c.forward)];
 const project=(p,c)=>p[2]>0?[c.width/2+c.focal*p[0]/p[2],c.height/2-c.focal*p[1]/p[2]]:null;
 function clipNear(points,near=1){const out=[];for(let i=0;i<points.length;i++){const a=points[i],b=points[(i+1)%points.length],inside=a[2]>=near,next=b[2]>=near;if(inside)out.push(a);if(inside!==next){const t=(near-a[2])/(b[2]-a[2]);out.push(a.map((v,k)=>v+t*(b[k]-v)));}}return out;}
 function rayClearance(distance,surfaceHeight,elevation,range,wavelength){const cosine=Math.cos(elevation),along=distance*cosine+surfaceHeight*Math.sin(elevation),clearance=distance*Math.sin(elevation)-surfaceHeight*cosine,radius=fresnel(wavelength,along,range);return {along_m:along,clearance_m:clearance,fresnel_radius_m:radius,clearance_ratio:radius>0?clearance/radius:null};}
 globalThis.SceneModel={A,B,D,dot,geodetic,fromECEF,frame,direction,toENU,toECEF,earthVector,enuVector,shellDistance,blocked,fresnel,fresnelMesh,displayPoint,camera,cameraPoint,project,clipNear,rayClearance};
})();
