import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

const LAYOUT = {
  T1: { x: -3.4, z: -1.9, shape: "round", w: 1.05, d: 1.05, seats: 2 },
  T2: { x: -3.4, z: 1.7,  shape: "round", w: 1.05, d: 1.05, seats: 2 },
  T3: { x: 0.0,  z: -1.9, shape: "rect",  w: 1.45, d: 1.45, seats: 4 },
  T4: { x: 0.0,  z: 1.7,  shape: "rect",  w: 1.45, d: 1.45, seats: 4 },
  T5: { x: 3.5,  z: -1.9, shape: "rect",  w: 2.25, d: 1.35, seats: 6 },
  T6: { x: 3.5,  z: 1.7,  shape: "rect",  w: 2.85, d: 1.40, seats: 8 },
};

const STATE_COLORS = {
  free:     { base: new THREE.Color("#e3d6c1"), emissive: new THREE.Color("#10b981"), ring: new THREE.Color("#059669") },
  occupied: { base: new THREE.Color("#d97724"), emissive: new THREE.Color("#f59e0b"), ring: new THREE.Color("#d97706") },
  blocked:  { base: new THREE.Color("#f3959f"), emissive: new THREE.Color("#e11d48"), ring: new THREE.Color("#e11d48") },
};

function makeLabelTexture(text) {
  const c = document.createElement("canvas");
  c.width = 160;
  c.height = 64;
  const ctx = c.getContext("2d");
  ctx.clearRect(0, 0, c.width, c.height);
  ctx.font = "600 32px 'JetBrains Mono', monospace";
  ctx.fillStyle = "rgba(24, 24, 27, 0.88)";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(text, c.width / 2, c.height / 2);
  const tex = new THREE.CanvasTexture(c);
  tex.anisotropy = 4;
  return tex;
}

export class FloorScene {
  constructor(canvas, { onHover, onSelect } = {}) {
    this.canvas = canvas;
    this.onHover = onHover || (() => {});
    this.onSelect = onSelect || (() => {});

    this.scene = new THREE.Scene();
    this.scene.fog = new THREE.FogExp2("#f1efe7", 0.022);

    this.camera = new THREE.PerspectiveCamera(40, 1, 0.1, 80);
    this.defaultCamPos = new THREE.Vector3(0.2, 8.6, 10.6);
    this.defaultTarget = new THREE.Vector3(0.0, 0.2, 0.0);
    this.camera.position.copy(this.defaultCamPos);

    this.renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.05;

    this.controls = new OrbitControls(this.camera, canvas);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.06;
    this.controls.maxPolarAngle = Math.PI / 2.22;
    this.controls.minPolarAngle = 0.28;
    this.controls.minDistance = 6;
    this.controls.maxDistance = 18;
    this.controls.target.copy(this.defaultTarget);

    this.raycaster = new THREE.Raycaster();
    this.pointer = new THREE.Vector2(-99, -99);
    this.hoveredId = null;
    this.selectedId = null;
    this.desiredTarget = this.defaultTarget.clone();
    this.cameraResetting = false;

    this.tables = new Map();
    this.hitMeshes = [];
    this.waves = [];
    this.tableDataMap = new Map();
    this.clock = new THREE.Clock();

    this._setupLights();
    this._setupFloor();
    this._buildTables();
    this._bindEvents();
    this._resize();
    this._animate();
  }

  _setupLights() {
    const hemi = new THREE.HemisphereLight("#ffffff", "#cfc9bc", 1.15);
    this.scene.add(hemi);

    const key = new THREE.DirectionalLight("#fff8eb", 1.35);
    key.position.set(5, 11, 6);
    key.castShadow = true;
    key.shadow.mapSize.set(1024, 1024);
    key.shadow.camera.near = 2;
    key.shadow.camera.far = 28;
    key.shadow.camera.left = -8;
    key.shadow.camera.right = 8;
    key.shadow.camera.top = 6;
    key.shadow.camera.bottom = -6;
    key.shadow.bias = -0.0006;
    this.scene.add(key);

    const rim = new THREE.DirectionalLight("#e0e7ff", 0.5);
    rim.position.set(-7, 5, -6);
    this.scene.add(rim);
  }

  _setupFloor() {
    const floorGeo = new THREE.PlaneGeometry(44, 44);
    const floorMat = new THREE.MeshStandardMaterial({
      color: "#ebe8de",
      roughness: 0.92,
      metalness: 0.02,
    });
    const floor = new THREE.Mesh(floorGeo, floorMat);
    floor.rotation.x = -Math.PI / 2;
    floor.receiveShadow = true;
    this.scene.add(floor);

    const grid = new THREE.GridHelper(22, 22, "#d2cec2", "#e0dcd0");
    grid.position.y = 0.004;
    grid.material.transparent = true;
    grid.material.opacity = 0.75;
    this.scene.add(grid);

    // Subtle architectural perimeter frame
    const frameGeo = new THREE.EdgesGeometry(new THREE.BoxGeometry(10.8, 0.02, 7.2));
    const frameMat = new THREE.LineBasicMaterial({ color: "#b5afa0", transparent: true, opacity: 0.9 });
    const frame = new THREE.LineSegments(frameGeo, frameMat);
    frame.position.set(0.05, 0.015, -0.1);
    this.scene.add(frame);
  }

  _buildChairs(group, spec) {
    const chairMat = new THREE.MeshStandardMaterial({
      color: "#cdc4b4",
      roughness: 0.72,
      metalness: 0.08,
    });
    const positions = [];
    if (spec.shape === "round") {
      positions.push({ x: -0.78, z: 0, rot: Math.PI / 2 });
      positions.push({ x: 0.78, z: 0, rot: -Math.PI / 2 });
    } else if (spec.seats === 4) {
      positions.push({ x: 0, z: -1.0, rot: 0 });
      positions.push({ x: 0, z: 1.0, rot: Math.PI });
      positions.push({ x: -1.0, z: 0, rot: Math.PI / 2 });
      positions.push({ x: 1.0, z: 0, rot: -Math.PI / 2 });
    } else {
      const cols = spec.seats === 6 ? [-0.62, 0.62] : [-0.95, 0, 0.95];
      cols.forEach(cx => {
        positions.push({ x: cx, z: -0.96, rot: 0 });
        positions.push({ x: cx, z: 0.96, rot: Math.PI });
      });
      positions.push({ x: -(spec.w / 2 + 0.34), z: 0, rot: Math.PI / 2 });
      positions.push({ x: spec.w / 2 + 0.34, z: 0, rot: -Math.PI / 2 });
    }

    for (const p of positions) {
      const chair = new THREE.Group();
      const seat = new THREE.Mesh(new THREE.BoxGeometry(0.38, 0.06, 0.36), chairMat);
      seat.position.y = 0.42;
      seat.castShadow = true;
      chair.add(seat);

      const back = new THREE.Mesh(new THREE.BoxGeometry(0.38, 0.34, 0.05), chairMat);
      back.position.set(0, 0.60, -0.16);
      back.castShadow = true;
      chair.add(back);

      chair.position.set(p.x, 0, p.z);
      chair.rotation.y = p.rot;
      group.add(chair);
    }
  }

  _buildTables() {
    for (const [id, spec] of Object.entries(LAYOUT)) {
      const group = new THREE.Group();
      group.position.set(spec.x, 0, spec.z);

      // Pedestal leg(s)
      const legMat = new THREE.MeshStandardMaterial({ color: "#4f4337", roughness: 0.55, metalness: 0.3 });
      const legGeo = spec.shape === "round"
        ? new THREE.CylinderGeometry(0.08, 0.24, 0.72, 20)
        : new THREE.BoxGeometry(spec.w * 0.45, 0.72, spec.d * 0.42);
      const leg = new THREE.Mesh(legGeo, legMat);
      leg.position.y = 0.36;
      leg.castShadow = true;
      group.add(leg);

      // Tabletop
      const topMat = new THREE.MeshStandardMaterial({
        color: STATE_COLORS.free.base.clone(),
        emissive: STATE_COLORS.free.emissive.clone(),
        emissiveIntensity: 0.08,
        roughness: 0.36,
        metalness: 0.28,
      });
      const topGeo = spec.shape === "round"
        ? new THREE.CylinderGeometry(spec.w * 0.56, spec.w * 0.56, 0.08, 32)
        : new THREE.BoxGeometry(spec.w, 0.08, spec.d);
      const top = new THREE.Mesh(topGeo, topMat);
      top.position.y = 0.76;
      top.castShadow = true;
      top.receiveShadow = true;
      top.userData.tableId = id;
      group.add(top);
      this.hitMeshes.push(top);

      // Subtle status ring on the floor
      const ringRadius = Math.max(spec.w, spec.d) * 0.68;
      const ringGeo = new THREE.RingGeometry(ringRadius, ringRadius + 0.035, 48);
      const ringMat = new THREE.MeshBasicMaterial({
        color: STATE_COLORS.free.ring.clone(),
        side: THREE.DoubleSide,
        transparent: true,
        opacity: 0.35,
      });
      const ring = new THREE.Mesh(ringGeo, ringMat);
      ring.rotation.x = -Math.PI / 2;
      ring.position.y = 0.015;
      group.add(ring);

      // Warm candlelight orb (visible when occupied)
      const orbMat = new THREE.MeshBasicMaterial({
        color: "#fbbf24",
        transparent: true,
        opacity: 0,
      });
      const orb = new THREE.Mesh(new THREE.SphereGeometry(0.09, 18, 18), orbMat);
      orb.position.set(0, 0.98, 0);
      orb.scale.setScalar(0.01);
      group.add(orb);

      const glow = new THREE.PointLight("#f59e0b", 0, 3.2, 2);
      glow.position.set(0, 1.15, 0);
      group.add(glow);

      // Wireframe barrier box (visible when blocked)
      const cageGeo = new THREE.EdgesGeometry(new THREE.BoxGeometry(spec.w + 0.22, 0.95, spec.d + 0.22));
      const cageMat = new THREE.LineBasicMaterial({
        color: "#e11d48",
        transparent: true,
        opacity: 0,
      });
      const cage = new THREE.LineSegments(cageGeo, cageMat);
      cage.position.y = 0.48;
      group.add(cage);

      // Minimal floating ID sprite
      const spriteMat = new THREE.SpriteMaterial({
        map: makeLabelTexture(id),
        transparent: true,
        opacity: 0.85,
        depthWrite: false,
      });
      const label = new THREE.Sprite(spriteMat);
      label.scale.set(0.9, 0.36, 1);
      label.position.set(0, 1.32, 0);
      group.add(label);

      this._buildChairs(group, spec);
      this.scene.add(group);

      this.tables.set(id, {
        id,
        spec,
        group,
        top,
        topMat,
        ring,
        ringMat,
        orb,
        orbMat,
        glow,
        cage,
        cageMat,
        label,
        state: "free",
        lift: 0,
      });
    }
  }

  _bindEvents() {
    this._onPointerMove = (e) => {
      const rect = this.canvas.getBoundingClientRect();
      this.pointer.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
      this.pointer.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
      this.raycaster.setFromCamera(this.pointer, this.camera);
      const hits = this.raycaster.intersectObjects(this.hitMeshes, false);
      const nextId = hits.length ? hits[0].object.userData.tableId : null;
      if (nextId !== this.hoveredId) {
        this.hoveredId = nextId;
        this.canvas.style.cursor = nextId ? "pointer" : "grab";
        this.onHover(nextId ? this.tableDataMap.get(nextId) || { id: nextId } : null);
      }
    };

    this._onClick = () => {
      if (!this.hoveredId) {
        this.selectedId = null;
        this.onSelect(null);
        return;
      }
      this.selectedId = this.hoveredId;
      const entry = this.tables.get(this.hoveredId);
      if (entry) {
        this.desiredTarget.set(entry.spec.x * 0.55, 0.2, entry.spec.z * 0.55);
        this.cameraResetting = true;
        this.pulseTable(this.hoveredId, entry.state);
      }
      this.onSelect(this.tableDataMap.get(this.hoveredId) || { id: this.hoveredId });
    };

    this.canvas.addEventListener("pointermove", this._onPointerMove);
    this.canvas.addEventListener("click", this._onClick);

    this._resizeObserver = new ResizeObserver(() => this._resize());
    this._resizeObserver.observe(this.canvas.parentElement);
  }

  _resize() {
    const parent = this.canvas.parentElement;
    if (!parent) return;
    const w = parent.clientWidth || 1;
    const h = parent.clientHeight || 1;
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h, false);
  }

  setSelected(id) {
    this.selectedId = id;
  }

  resetCamera() {
    this.selectedId = null;
    this.desiredTarget.copy(this.defaultTarget);
    this.camera.position.copy(this.defaultCamPos);
    this.cameraResetting = false;
  }

  updateState(tablesPayload) {
    for (const t of tablesPayload) {
      const prev = this.tableDataMap.get(t.id);
      this.tableDataMap.set(t.id, t);
      const entry = this.tables.get(t.id);
      if (entry) {
        if (prev && prev.state !== t.state) {
          this.pulseTable(t.id, t.state);
        }
        entry.state = t.state;
      }
    }
  }

  pulseTable(tableId, state = "occupied") {
    const entry = this.tables.get(tableId);
    if (!entry) return;
    const color = (STATE_COLORS[state] || STATE_COLORS.occupied).ring;
    const geo = new THREE.RingGeometry(0.45, 0.54, 48);
    const mat = new THREE.MeshBasicMaterial({
      color: color.clone(),
      side: THREE.DoubleSide,
      transparent: true,
      opacity: 0.9,
    });
    const mesh = new THREE.Mesh(geo, mat);
    mesh.rotation.x = -Math.PI / 2;
    mesh.position.set(entry.spec.x, 0.025, entry.spec.z);
    this.scene.add(mesh);
    this.waves.push({ mesh, mat, age: 0 });
  }

  _animate() {
    requestAnimationFrame(() => this._animate());
    const dt = Math.min(this.clock.getDelta(), 0.05);
    const elapsed = this.clock.elapsedTime;

    if (this.cameraResetting) {
      this.controls.target.lerp(this.desiredTarget, 0.08);
      if (this.controls.target.distanceTo(this.desiredTarget) < 0.02) {
        this.cameraResetting = false;
      }
    }
    this.controls.update();

    for (const entry of this.tables.values()) {
      const palette = STATE_COLORS[entry.state] || STATE_COLORS.free;
      const isHover = entry.id === this.hoveredId;
      const isSelected = entry.id === this.selectedId;
      const targetLift = (entry.state === "occupied" ? 0.06 : 0) + (isHover ? 0.10 : 0) + (isSelected ? 0.08 : 0);
      entry.lift += (targetLift - entry.lift) * 0.14;
      entry.group.position.y = entry.lift;

      entry.topMat.color.lerp(palette.base, 0.1);
      entry.topMat.emissive.lerp(palette.emissive, 0.1);
      const targetEmissive = isSelected ? 0.18 : isHover ? 0.14 : entry.state === "occupied" ? 0.10 : entry.state === "blocked" ? 0.10 : 0.02;
      entry.topMat.emissiveIntensity += (targetEmissive - entry.topMat.emissiveIntensity) * 0.12;

      entry.ringMat.color.lerp(palette.ring, 0.12);
      const pulse = 0.28 + 0.12 * Math.sin(elapsed * 2.2 + entry.spec.x);
      const targetRingOp = isSelected ? 0.95 : isHover ? 0.8 : entry.state === "free" ? 0.25 : pulse + 0.2;
      entry.ringMat.opacity += (targetRingOp - entry.ringMat.opacity) * 0.12;

      // Candlelight orb for occupied tables
      const isOccupied = entry.state === "occupied";
      const targetOrbOp = isOccupied ? 0.95 : 0;
      const targetOrbScale = isOccupied ? 1 : 0.01;
      entry.orbMat.opacity += (targetOrbOp - entry.orbMat.opacity) * 0.12;
      const curS = entry.orb.scale.x + (targetOrbScale - entry.orb.scale.x) * 0.14;
      entry.orb.scale.setScalar(curS);
      entry.orb.position.y = 0.98 + Math.sin(elapsed * 2.4 + entry.spec.z) * 0.035;
      entry.glow.intensity += ((isOccupied ? 1.15 : 0) - entry.glow.intensity) * 0.1;

      // Barrier cage for blocked tables
      const isBlocked = entry.state === "blocked";
      entry.cageMat.opacity += ((isBlocked ? 0.72 : 0) - entry.cageMat.opacity) * 0.12;
      entry.cage.scale.y += (((isBlocked ? 1 : 0.05)) - entry.cage.scale.y) * 0.12;

      // Keep floating label subtle
      entry.label.position.y = isOccupied ? 1.38 : 1.24;
      entry.label.material.opacity += ((isHover ? 1.0 : 0.78) - entry.label.material.opacity) * 0.14;
    }

    // Expanding shockwave rings
    for (let i = this.waves.length - 1; i >= 0; i--) {
      const w = this.waves[i];
      w.age += dt;
      const t = w.age / 1.15;
      if (t >= 1) {
        this.scene.remove(w.mesh);
        w.mesh.geometry.dispose();
        w.mat.dispose();
        this.waves.splice(i, 1);
        continue;
      }
      const scale = 1 + t * 4.4;
      w.mesh.scale.set(scale, scale, 1);
      w.mat.opacity = (1 - t) * 0.85;
    }

    this.renderer.render(this.scene, this.camera);
  }
}
