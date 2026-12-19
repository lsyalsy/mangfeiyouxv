import React, { useEffect, useRef, useState } from 'react'
import {
  Box, Crosshair, LoaderCircle, Minus, Plus, RotateCcw, Route as RouteIcon,
  Video, VideoOff, Focus,
} from 'lucide-react'
import { readFreshScenePose } from '../liveTelemetry.js'
import { useApp } from '../store.jsx'
import {
  dronesFromLegacySites, normalizeDroneLayout, rotorSpeedFor,
} from '../droneLayout.js'

const ASSET_ROOT = '/live-orchard/'
const ASSET_BASES = [ASSET_ROOT, '/assets/']
// 旧版静态服务器曾把缺失资源回退为 index.html 并长缓存；更换 URL 以绕过该缓存。
const DETAIL_ASSET_VERSION = 'orchard-v7-20261220-shared-tex-meshopt'
const VARIANTS = ['01', '02', '03', '04', '05']
const GRASS_TEXTURES = {
  map: 'grass_ground_diff_1k.jpg',
  normalMap: 'grass_ground_nor_gl_1k.jpg',
  roughnessMap: 'grass_ground_rough_1k.jpg',
}

async function fetchSceneJson(filename) {
  let lastError = null
  for (const base of ASSET_BASES) {
    const url = `${base}${filename}`
    try {
      const response = await fetch(`${url}?v=${DETAIL_ASSET_VERSION}`, { cache: 'no-cache' })
      if (!response.ok) throw new Error(`${filename} HTTP ${response.status}`)
      return { data: await response.json(), base }
    } catch (error) {
      lastError = error
    }
  }
  throw lastError || new Error(`${filename} 不可用`)
}

async function loadTextureWithFallback(loader, bases, filename) {
  let lastError = null
  const urls = []
  for (const base of bases) {
    // live-orchard 发布目录同时兼容根目录贴图；优先已存在路径，避免 404 噪声。
    urls.push(`${base}${filename}?v=${DETAIL_ASSET_VERSION}`,
              `${base}textures/${filename}?v=${DETAIL_ASSET_VERSION}`)
  }
  for (const url of [...new Set(urls)]) {
    try {
      return await loader.loadAsync(url)
    } catch (error) {
      lastError = error
    }
  }
  throw lastError || new Error(`${filename} 加载失败`)
}

function makeDrone(THREE, withDisplayPad = false) {
  const drone = new THREE.Group()
  const dark = new THREE.MeshStandardMaterial({ color: '#27332f', roughness: 0.58, metalness: 0.25 })
  const orange = new THREE.MeshStandardMaterial({ color: '#e7832f', roughness: 0.46, metalness: 0.08 })
  const carbon = new THREE.MeshStandardMaterial({ color: '#35423d', roughness: 0.7, metalness: 0.18 })
  if (withDisplayPad) {
    // 展示机坪只做低矮的深色圆盘，不再使用与主坪争夺注意力的白色 H 板。
    const padMaterial = new THREE.MeshStandardMaterial({ color: '#59645b', roughness: 0.94 })
    const pad = new THREE.Mesh(new THREE.CylinderGeometry(0.64, 0.68, 0.026, 32), padMaterial)
    pad.position.y = -0.325
    pad.receiveShadow = true
    drone.add(pad)
    const ring = new THREE.Mesh(
      new THREE.RingGeometry(0.76, 0.82, 40),
      new THREE.MeshBasicMaterial({
        color: '#e2eddb', transparent: true, opacity: 0.62,
        side: THREE.DoubleSide, depthWrite: false,
      }),
    )
    ring.rotation.x = -Math.PI / 2
    ring.position.y = -0.309
    drone.add(ring)
  }
  const body = new THREE.Mesh(new THREE.BoxGeometry(0.62, 0.2, 0.46), orange)
  body.position.y = 0.12
  body.castShadow = true
  drone.add(body)
  const canopy = new THREE.Mesh(new THREE.SphereGeometry(0.24, 16, 10), dark)
  canopy.scale.set(1, 0.55, 1.15)
  canopy.position.set(0, 0.25, -0.03)
  drone.add(canopy)
  const battery = new THREE.Mesh(new THREE.BoxGeometry(0.34, 0.12, 0.3), dark)
  battery.position.set(0, -0.04, 0.04)
  drone.add(battery)
  const arms = []
  for (const [x, z] of [[-0.48, -0.48], [0.48, -0.48], [-0.48, 0.48], [0.48, 0.48]]) {
    const arm = new THREE.Mesh(new THREE.CylinderGeometry(0.035, 0.045, 0.86, 8), carbon)
    arm.position.set(x * 0.52, 0.08, z * 0.52)
    arm.rotation.z = Math.PI / 2
    arm.rotation.y = Math.atan2(z, x)
    drone.add(arm)
    const motor = new THREE.Mesh(new THREE.CylinderGeometry(0.09, 0.1, 0.13, 12), dark)
    motor.position.set(x, 0.13, z)
    drone.add(motor)
    const rotor = new THREE.Group()
    rotor.position.set(x, 0.22, z)
    const blade = new THREE.Mesh(new THREE.BoxGeometry(0.72, 0.012, 0.075), carbon)
    blade.rotation.y = (x * z > 0) ? 0.35 : -0.35
    rotor.add(blade)
    const tip = new THREE.Mesh(
      new THREE.BoxGeometry(0.13, 0.016, 0.082),
      new THREE.MeshBasicMaterial({ color: '#f2c76b' }),
    )
    tip.position.x = 0.29
    rotor.add(tip)
    const blur = new THREE.Mesh(
      new THREE.CircleGeometry(0.37, 28),
      new THREE.MeshBasicMaterial({
        color: '#e8efe3', transparent: true, opacity: 0.16,
        side: THREE.DoubleSide, depthWrite: false,
      }),
    )
    blur.rotation.x = -Math.PI / 2
    blur.position.y = -0.004
    rotor.add(blur)
    rotor.userData.blur = blur
    drone.add(rotor)
    arms.push(rotor)
    const leg = new THREE.Mesh(new THREE.CylinderGeometry(0.018, 0.018, 0.28, 6), dark)
    leg.position.set(x * 0.7, -0.16, z * 0.7)
    drone.add(leg)
  }
  drone.userData.rotors = arms
  // 飞控模型原点在起落架上方；视觉模型整体稍抬高，避免停机坪穿插。
  drone.scale.setScalar(1.15)
  return drone
}

/**
 * 将独立 M300 资产放进现有 PX4 显示组。
 * GLB 自带 glTF 坐标转换和根缩放，因此以包围盒归一化，而不是再猜一套旋转。
 */
function installDetailedDrone(THREE, host, gltf) {
  const model = gltf.scene
  const sourceBox = new THREE.Box3().setFromObject(model)
  const sourceSize = sourceBox.getSize(new THREE.Vector3())
  const span = Math.max(sourceSize.x, sourceSize.z)
  if (!Number.isFinite(span) || span <= 0) throw new Error('M300 包围盒无效')

  const wrapper = new THREE.Group()
  wrapper.name = 'm300_detailed_visual'
  wrapper.add(model)
  const center = sourceBox.getCenter(new THREE.Vector3())
  model.position.x -= center.x
  model.position.z -= center.z
  model.position.y -= sourceBox.min.y
  const hostScale = host.scale.x || 1
  // 用户 M300 原始水平包围盒约 0.84~0.90m；V3 保留真实尺度，旧布局用 1.08m 展示。
  const targetSpan = host.userData.v3Dock ? 0.90 : 1.08
  wrapper.scale.setScalar(targetSpan / span / hostScale)
  // 原模型机头朝 -Y（Blender）；转到 Three 场景的 -Z 航向。
  wrapper.rotation.y = Math.PI
  // 布局原点比主坪面高 0.235 m；换算到宿主局部坐标，让起落架落在坪面。
  wrapper.position.y = -0.235 / (host.scale.y || 1)

  const rotors = []
  model.traverse(obj => {
    if (/^Rotor_0[1-4]_Pivot$/.test(obj.name)) rotors.push(obj)
    if (obj.isMesh) {
      obj.castShadow = true
      obj.receiveShadow = true
      obj.frustumCulled = true
    }
  })
  if (rotors.length !== 4) throw new Error(`M300 旋翼节点数量异常：${rotors.length}`)

  // 只替换视觉子节点；host 的位置、航向、标签和遥测插值保持不变。
  const oldVisuals = [...host.children]
  oldVisuals.forEach(child => host.remove(child))
  host.add(wrapper)
  host.userData.rotors = rotors
  host.userData.detailedModel = true
  host.userData.modelSpan = span * wrapper.scale.x
  if (gltf.animations?.length) {
    const mixer = new THREE.AnimationMixer(model)
    const actions = gltf.animations.map(clip => {
      const action = mixer.clipAction(clip)
      action.play()
      return action
    })
    host.userData.animationMixer = mixer
    host.userData.animationActions = actions
  }
  return () => {
    host.userData.animationMixer?.stopAllAction()
    host.userData.animationMixer = null
    host.remove(wrapper)
    model.traverse(obj => {
      if (obj.geometry) obj.geometry.dispose()
      if (obj.material) {
        const materials = Array.isArray(obj.material) ? obj.material : [obj.material]
        materials.forEach(material => {
          Object.values(material).forEach(value => {
            if (value?.isTexture) value.dispose()
          })
          material.dispose()
        })
      }
    })
  }
}

function disposeObject(root, disposeResources = true) {
  if (!disposeResources) return
  const geometries = new Set()
  const materials = new Set()
  root.traverse(obj => {
    if (obj.geometry) geometries.add(obj.geometry)
    if (obj.material) {
      if (Array.isArray(obj.material)) obj.material.forEach(m => materials.add(m))
      else materials.add(obj.material)
    }
  })
  geometries.forEach(g => g.dispose())
  materials.forEach(m => {
    for (const value of Object.values(m)) {
      if (value?.isTexture) value.dispose()
    }
    m.dispose()
  })
}

/**
 * 合成果园实时三维。所有飞机坐标均为相对 committed home 的 Three 坐标。
 * 初始化只执行一次；SSE 状态通过 ref 进入渲染循环，不重建场景或轨迹。
 */
export default function LiveOrchardScene({ status, fleet, track, missionData, stale = false }) {
  const { data } = useApp()
  const liveOrchard = data?.live_orchard || {}
  const mountRef = useRef(null)
  const runtimeRef = useRef(null)
  const latestRef = useRef({ status, fleet, track, missionData, stale })
  latestRef.current = { status, fleet, track, missionData, stale }
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [treeCount, setTreeCount] = useState(0)
  const [view, setViewMode] = useState('overview')
  const [follow, setFollow] = useState(false)
  const [quality, setQuality] = useState('smooth')
  const [fps, setFps] = useState(0)
  const [layers, setLayers] = useState({
    trees: true,
    roads: true,
    route: true,
    docks: true,
    drones: true,
  })
  const layersRef = useRef(layers)
  layersRef.current = layers
  const followRef = useRef(follow)
  followRef.current = follow
  const qualityRef = useRef(quality)
  qualityRef.current = quality

  useEffect(() => {
    if (!mountRef.current) return undefined
    let disposed = false
    let runtime = null
    setLoading(true)
    setError('')
    Promise.all([
      import('three'),
      import('three/examples/jsm/controls/OrbitControls.js'),
      import('three/examples/jsm/loaders/GLTFLoader.js'),
      import('three/examples/jsm/libs/meshopt_decoder.module.js'),
      import('three/examples/jsm/lines/Line2.js'),
      import('three/examples/jsm/lines/LineGeometry.js'),
      import('three/examples/jsm/lines/LineMaterial.js'),
    ]).then(async ([THREE, { OrbitControls }, { GLTFLoader }, { MeshoptDecoder },
                    { Line2 }, { LineGeometry }, { LineMaterial }]) => {
      if (disposed || !mountRef.current) return
      const container = mountRef.current
      const manifest = latestRef.current.missionData?.manifest
      const home = manifest?.home_site || { x: 14.960386, y: -15.149575, z: 0.321289 }
      const layoutPromise = fetchSceneJson('drone_layout_v3.json')
        .then(({ data }) => {
          if (data?.schema !== 'mango-drone-layout-v3-docks'
              || data?.zones?.length !== 4 || data?.count !== 8
              || !data?.zones?.every(zone => zone.dock?.asset)
              || data?.drones?.some(drone => !Number.isFinite(drone.x))) {
            throw new Error('v3 双舱布局 schema/4 舱 8 机/有限坐标校验失败')
          }
          return normalizeDroneLayout(data, home)
        })
        .catch(error => {
          console.info('v3 双舱布局不可用，回退 v2', error?.message || error)
          return fetchSceneJson('drone_layout_v2.json')
            .then(({ data }) => {
              if (data?.schema !== 'mango-drone-layout-v2'
                  || data?.zones?.length !== 4 || data?.count !== 8
                  || data?.drones?.some(drone => !Number.isFinite(drone.x))) {
                throw new Error('v2 布局 schema/4 区 8 机/有限坐标校验失败')
              }
              return normalizeDroneLayout(data, home)
            })
        })
        .catch(error => {
          console.info('v2 布局不可用，回退历史布局', error?.message || error)
          return fetchSceneJson('drone_layout.json')
            .then(({ data }) => normalizeDroneLayout(data, home))
        })
        .catch(() => null)
      const infrastructurePromise = fetchSceneJson('paths_v4.json')
        .catch(() => fetchSceneJson('paths_v3.json'))
        .catch(() => fetchSceneJson('paths_v2.json'))
        .then(paths => Promise.all([
          fetchSceneJson('terrain_full.json').catch(() => null),
          Promise.resolve(paths),
        ]))
      const scene = new THREE.Scene()
      scene.background = new THREE.Color('#dfe9e4')
      // 2 km 级合成地形需要能纵览全园；雾只作轻微纵深提示，不再遮蔽几百米外道路。
      scene.fog = new THREE.FogExp2('#dfe9e4', 0.00008)
      const camera = new THREE.PerspectiveCamera(43, 1, 0.15, 16000)
      const homePosition = new THREE.Vector3(18, 17, 23)
      const homeTarget = new THREE.Vector3(1.0, 0.8, -3.0)
      const closePosition = new THREE.Vector3(12.0, 38.0, 26.0)
      const closeTarget = new THREE.Vector3(1.0, 0.7, -3.0)
      const overviewPosition = new THREE.Vector3(1000, 1200, 1200)
      const overviewDirection = overviewPosition.clone().normalize()
      const overviewTarget = new THREE.Vector3(-70, 0, 85)
      const topDirection = new THREE.Vector3(0, 1, 0.08).normalize()
      let overviewView = true
      let zoneFocusView = false
      let overviewFitDistance = 2200
      let overviewTopDistance = 2600
      let forestOverview = false
      camera.position.copy(overviewTarget).add(overviewPosition)
      const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'high-performance' })
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.65))
      renderer.outputColorSpace = THREE.SRGBColorSpace
      renderer.toneMapping = THREE.ACESFilmicToneMapping
      renderer.toneMappingExposure = 1.06
      renderer.shadowMap.enabled = true
      renderer.shadowMap.type = THREE.PCFSoftShadowMap
      let currentQuality = 'high'
      const applyQuality = mode => {
        currentQuality = mode
        const high = mode === 'high'
        renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, high ? 1.65 : 1))
        renderer.shadowMap.enabled = high
        sun.castShadow = high
        renderer.shadowMap.needsUpdate = true
        resize()
      }
      renderer.domElement.setAttribute('aria-label', 'SITE_03 合成果园与实时无人机三维视图')
      camera.aspect = (container.clientWidth || 800) / (container.clientHeight || 480)
      camera.updateProjectionMatrix()
      container.appendChild(renderer.domElement)
      const controls = new OrbitControls(camera, renderer.domElement)
      controls.target.copy(overviewTarget)
      controls.enableDamping = true
      controls.dampingFactor = 0.075
      controls.minDistance = 4
      controls.maxDistance = 5200
      controls.maxPolarAngle = Math.PI * 0.495
      controls.update()

      scene.add(new THREE.HemisphereLight(0xf5fbff, 0x65745c, 2.0))
      const sun = new THREE.DirectionalLight(0xfff2d7, 3.0)
      sun.position.set(-65, 105, 48)
      sun.castShadow = true
      sun.shadow.mapSize.set(2048, 2048)
      sun.shadow.camera.left = -82
      sun.shadow.camera.right = 82
      sun.shadow.camera.top = 82
      sun.shadow.camera.bottom = -82
      sun.shadow.camera.near = 5
      sun.shadow.camera.far = 240
      sun.shadow.bias = -0.00035
      scene.add(sun)
      // 冷色弱补光只照亮舱内暗色机身，不改变太阳方向或阴影。
      const droneFill = new THREE.DirectionalLight(0xdbe9ff, 1.25)
      droneFill.position.set(55, 42, -70)
      scene.add(droneFill)

      const world = new THREE.Group()
      world.position.set(-home.x, -home.z, home.y)
      world.name = 'legacy_environment_with_roads'
      scene.add(world)
      // 新 paths_v3/v2 已包含主路、支路与停机坪连接路；保留旧 GLB 道路会共面闪烁。
      const legacyRoadMaterials = new Set()
      const loader = new GLTFLoader()
      // 树变体使用 EXT_meshopt_compression + 外部共享贴图；GLTFLoader 需先接好解码器。
      loader.setMeshoptDecoder(MeshoptDecoder)
      const environment = await loader.loadAsync(
        `${ASSET_ROOT}orchard_environment.glb?v=${DETAIL_ASSET_VERSION}`)
      if (disposed) { disposeObject(environment.scene); return }
      environment.scene.traverse(obj => {
        if (!obj.isMesh) return
        obj.receiveShadow = true
        obj.castShadow = true
        if (obj.material) {
          // Blender 噪声道路材质未导出 baseColor；glTF 缺省值是白色。
          // 仅修复这条道路的底色，地形/标牌/停机坪贴图保持原样。
          if (obj.material.name === 'Road_Compacted_Earth') {
            obj.material.color.set('#6b5237')
            obj.material.metalness = 0
            legacyRoadMaterials.add(obj.material)
            obj.userData.legacyRoad = true
          }
          obj.material.roughness = Math.max(0.82, obj.material.roughness ?? 0.9)
        }
      })
      world.add(environment.scene)

      // 导出的 glTF 未保留 PAD_* 父级名称；实测 5 个历史展示坪分别由
      // Object_21* / Object_3.* / Object_6.* 三个网格组成。只隐藏这些节点。
      let legacyPadNodesHidden = 0
      const setLegacyPadsVisible = visible => {
        legacyPadNodesHidden = 0
        environment.scene.traverse(obj => {
          // GLTFLoader 会删掉节点名中的点：Object_3.001 -> Object_3001。
          if (!/^Object_(?:21|3|6)(?:[._]?\d{3})?$/.test(obj.name)) return
          obj.visible = visible
          if (!visible) legacyPadNodesHidden += 1
        })
        container.dataset.legacyPadNodesHidden = String(legacyPadNodesHidden)
      }

      const layout = await layoutPromise
      setLegacyPadsVisible(!layout?.v3)
      const [terrainResult, pathResult] = await infrastructurePromise
      const fullTerrain = terrainResult?.data
      const pathNetwork = pathResult?.data
      let fitTerrainToDirection = null
      if (fullTerrain?.positions?.length && fullTerrain?.uvs?.length) {
        // 完整 terrain.obj 三角面，UV 按 2m/张；替换“只有主坪附近绿圈”的视觉。
        const terrainGeometry = new THREE.BufferGeometry()
        const terrainPositions = new Float32Array(fullTerrain.positions.length)
        for (let index = 0; index < fullTerrain.positions.length; index += 3) {
          terrainPositions[index] = fullTerrain.positions[index] - home.x
          terrainPositions[index + 1] = fullTerrain.positions[index + 2] - home.z
          terrainPositions[index + 2] = -(fullTerrain.positions[index + 1] - home.y)
        }
        terrainGeometry.setAttribute('position', new THREE.BufferAttribute(terrainPositions, 3))
        terrainGeometry.setAttribute('uv', new THREE.Float32BufferAttribute(fullTerrain.uvs, 2))
        if (fullTerrain.colors?.length) {
          terrainGeometry.setAttribute('color', new THREE.Float32BufferAttribute(fullTerrain.colors, 3))
        }
        terrainGeometry.computeVertexNormals()
        terrainGeometry.computeBoundingBox()
        const terrainBounds = terrainGeometry.boundingBox.clone()
        terrainBounds.getCenter(overviewTarget)
        // 逐个包围盒角点计算所需相机距离，比外接球估算更贴合实际地形。
        const verticalFov = THREE.MathUtils.degToRad(camera.fov)
        const halfFovTangent = Math.tan(verticalFov / 2)
        fitTerrainToDirection = (direction, margin = 1.12, bounds = terrainBounds) => {
          const forward = direction.clone().negate()
          const right = new THREE.Vector3().crossVectors(forward, new THREE.Vector3(0, 1, 0)).normalize()
          const cameraUp = new THREE.Vector3().crossVectors(right, forward).normalize()
          const corners = []
          for (const x of [bounds.min.x, bounds.max.x]) {
            for (const y of [bounds.min.y, bounds.max.y]) {
              for (const z of [bounds.min.z, bounds.max.z]) {
                corners.push(new THREE.Vector3(x, y, z).sub(overviewTarget))
              }
            }
          }
          let distance = 1500
          corners.forEach(point => {
            const along = point.dot(direction)
            distance = Math.max(
              distance,
              along + Math.abs(point.dot(cameraUp)) / halfFovTangent,
              along + Math.abs(point.dot(right)) / (halfFovTangent * camera.aspect),
            )
          })
          return distance * margin
        }
        overviewFitDistance = fitTerrainToDirection(overviewDirection)
        overviewTopDistance = fitTerrainToDirection(topDirection, 1.08)
        controls.maxDistance = Math.max(5200, overviewFitDistance * 2.4)
        camera.far = Math.max(8000, overviewFitDistance * 5)
        camera.position.copy(overviewTarget).addScaledVector(overviewDirection, overviewFitDistance)
        controls.target.copy(overviewTarget)
        controls.update()
        container.dataset.overviewFitDistance = overviewFitDistance.toFixed(1)
        camera.updateProjectionMatrix()
        // OBJ 每面独立顶点便于 UV，但直接计算法线会让 4284 个大三角面出现硬边。
        // 按世界位置平均相邻面法线，仅平滑光照，不改变地形几何或碰撞。
        const normalAttribute = terrainGeometry.getAttribute('normal')
        const normalSums = new Map()
        for (let index = 0; index < terrainPositions.length / 3; index += 1) {
          const key = `${terrainPositions[index * 3].toFixed(4)},${terrainPositions[index * 3 + 1].toFixed(4)},${terrainPositions[index * 3 + 2].toFixed(4)}`
          const sum = normalSums.get(key) || [0, 0, 0]
          sum[0] += normalAttribute.getX(index)
          sum[1] += normalAttribute.getY(index)
          sum[2] += normalAttribute.getZ(index)
          normalSums.set(key, sum)
        }
        for (let index = 0; index < terrainPositions.length / 3; index += 1) {
          const key = `${terrainPositions[index * 3].toFixed(4)},${terrainPositions[index * 3 + 1].toFixed(4)},${terrainPositions[index * 3 + 2].toFixed(4)}`
          const sum = normalSums.get(key)
          const length = Math.hypot(...sum) || 1
          normalAttribute.setXYZ(index, sum[0] / length, sum[1] / length, sum[2] / length)
        }
        normalAttribute.needsUpdate = true
        const terrainTextures = {}
        const textureLoader = new THREE.TextureLoader()
        await Promise.all(Object.entries(GRASS_TEXTURES).map(async ([key, filename]) => {
          terrainTextures[key] = await loadTextureWithFallback(
            textureLoader, [ASSET_ROOT, `${ASSET_ROOT}textures/`], filename)
          terrainTextures[key].wrapS = THREE.RepeatWrapping
          terrainTextures[key].wrapT = THREE.RepeatWrapping
          terrainTextures[key].anisotropy = Math.min(8, renderer.capabilities.getMaxAnisotropy())
          terrainTextures[key].colorSpace = key === 'map' ? THREE.SRGBColorSpace : THREE.NoColorSpace
        }))
        const terrainMaterial = new THREE.MeshStandardMaterial({
          ...terrainTextures, vertexColors: true, roughness: 1, metalness: 0,
          normalScale: new THREE.Vector2(0.42, 0.42),
          polygonOffset: true, polygonOffsetFactor: -1, polygonOffsetUnits: -1,
        })
        const terrainMesh = new THREE.Mesh(terrainGeometry, terrainMaterial)
        terrainMesh.name = 'terrain_full_grass_v2'
        terrainMesh.receiveShadow = true
        scene.add(terrainMesh)
        container.dataset.fullTerrainTriangles = String(fullTerrain.triangle_count || 0)
      } else {
        container.dataset.fullTerrain = 'unavailable'
      }
      let pathGroup = null
      const roadMaterials = []
      const overviewLineMaterials = []
      const overviewRoadLines = new THREE.Group()
      overviewRoadLines.name = 'overview_road_centerlines_no_terrain_occlusion'
      scene.add(overviewRoadLines)
      const roadKindOffset = {
        public_road: 0.012, road_spur: 0.028, pad_link: 0.044, pedestrian_trail: 0.06,
      }
      if (pathNetwork?.ribbons?.length) {
        pathGroup = new THREE.Group()
        pathGroup.name = 'orchard_full_road_network'
        const sharedEarthMaterial = new THREE.MeshStandardMaterial({
          color: '#846846', roughness: 1, metalness: 0,
        })
        const pathMaterials = {
          public_road: sharedEarthMaterial,
          road_spur: sharedEarthMaterial,
          pad_link: sharedEarthMaterial,
          pedestrian_trail: sharedEarthMaterial,
        }
        roadMaterials.push(...Object.values(pathMaterials))
        pathNetwork.ribbons.forEach(ribbon => {
          const geometry = new THREE.BufferGeometry()
          const local = []
          const surfaceLift = roadKindOffset[ribbon.kind] ?? 0.04
          for (let i = 0; i < ribbon.positions.length; i += 3) {
            local.push(ribbon.positions[i] - home.x,
                       ribbon.positions[i + 2] - home.z + surfaceLift,
                       -(ribbon.positions[i + 1] - home.y))
          }
          geometry.setAttribute('position', new THREE.Float32BufferAttribute(local, 3))
          // Blender +Z -> Three +Y 的坐标变换本身使绕序反转一次；生成器
          // 已给出 Blender 朝上的 CCW 索引，不能再交换，否则路面会被剔除。
          geometry.setIndex(ribbon.indices)
          geometry.computeVertexNormals()
          const material = pathMaterials[ribbon.kind] || pathMaterials.pad_link
          material.polygonOffset = true
          material.polygonOffsetFactor = -2
          material.polygonOffsetUnits = -2
          const mesh = new THREE.Mesh(geometry, material)
          mesh.name = ribbon.name
          mesh.receiveShadow = true
          pathGroup.add(mesh)

          // 总览使用贴地中心线；高度取同一横断面的两侧顶点，不能把山路压到 home 高程。
          const centerPoints = (ribbon.points || []).map((point, pointIndex) => {
            const left = pointIndex * 6
            const right = left + 3
            const groundZ = Number.isFinite(ribbon.positions[left + 2])
              && Number.isFinite(ribbon.positions[right + 2])
              ? (ribbon.positions[left + 2] + ribbon.positions[right + 2]) * 0.5
              : (point[2] ?? home.z)
            return new THREE.Vector3(
              point[0] - home.x,
              groundZ - home.z + 0.8,
              -(point[1] - home.y),
            )
          })
          if (centerPoints.length > 1) {
            const positions = centerPoints.flatMap(point => [point.x, point.y, point.z])
            const lineGeometry = new LineGeometry()
            lineGeometry.setPositions(positions)
            const lineMaterial = new LineMaterial({
              color: ribbon.kind === 'public_road' ? '#ffd58f' : '#f2bd78',
              linewidth: ribbon.kind === 'public_road' ? 4.2 : 3.0,
              transparent: true, opacity: 0.96,
              depthTest: !overviewView, depthWrite: false,
            })
            lineMaterial.resolution.set(container.clientWidth || 800,
                                        container.clientHeight || 480)
            const line = new Line2(lineGeometry, lineMaterial)
            line.renderOrder = 40
            line.frustumCulled = false
            line.name = `${ribbon.name}_overview_centerline`
            overviewRoadLines.add(line)
            overviewLineMaterials.push(lineMaterial)
          }
        })
        scene.add(pathGroup)
        // 新路网可用时，旧 GLB 中同名主路不再重复绘制。
        environment.scene.traverse(obj => {
          if (obj.userData.legacyRoad) obj.visible = false
        })
        container.dataset.pathCount = String(pathNetwork.ribbons.length)
        container.dataset.pathNetworkVersion = pathNetwork.schema || 'unknown'
        container.dataset.legacyRoadsHidden = '4'
      }

      const instances = await fetch(`${ASSET_ROOT}tree_instances.json`, { cache: 'force-cache' })
      if (!instances.ok) throw new Error(`树位数据 HTTP ${instances.status}`)
      const rows = await instances.json()
      const counts = { 1: 0, 2: 0, 3: 0, 4: 0, 5: 0 }
      rows.forEach(row => { counts[row[1]] = (counts[row[1]] || 0) + 1 })
      const treeGroups = []
      const crownMaterials = new Set()
      const matrix = new THREE.Matrix4()
      const position = new THREE.Vector3()
      const quaternion = new THREE.Quaternion()
      const scale = new THREE.Vector3()
      const euler = new THREE.Euler()
      // 5 个变体共用同一套外部贴图；先加载 01 号变体让 7 张贴图进入 HTTP 缓存，
      // 其余变体再并行加载，避免冷启动时并发重复拉取共享贴图。
      const variantGltfs = new Map()
      variantGltfs.set(VARIANTS[0], await loader.loadAsync(
        `${ASSET_ROOT}mango_variant_${VARIANTS[0]}.glb?v=${DETAIL_ASSET_VERSION}`))
      const restGltfs = await Promise.all(VARIANTS.slice(1).map(variant => loader.loadAsync(
        `${ASSET_ROOT}mango_variant_${variant}.glb?v=${DETAIL_ASSET_VERSION}`)))
      restGltfs.forEach((gltf, index) => variantGltfs.set(VARIANTS[index + 1], gltf))
      await Promise.all(VARIANTS.map(async (variant, index) => {
        const gltf = variantGltfs.get(variant)
        const sourceMeshes = []
        gltf.scene.traverse(obj => { if (obj.isMesh) sourceMeshes.push(obj) })
        if (!sourceMeshes.length) throw new Error(`树木变体 ${variant} 没有网格`)
        const count = counts[index + 1] || 0
        for (const sourceMesh of sourceMeshes) {
          // 一个 glTF mesh 可能拆成树干/枝叶等多个 primitive，必须全部实例化。
          sourceMesh.updateWorldMatrix(true, false)
          // meshopt/KHR_mesh_quantization 的 POSITION 是归一化 Int16；applyMatrix4 只能写浮点，
          // 必须先把量化坐标还原成 Float32，否则会被截断成错误树形。
          const positionAttr = sourceMesh.geometry.getAttribute('position')
          if (positionAttr?.normalized) {
            const positions = new Float32Array(positionAttr.count * 3)
            for (let vertex = 0; vertex < positionAttr.count; vertex += 1) {
              positions[vertex * 3] = positionAttr.getX(vertex)
              positions[vertex * 3 + 1] = positionAttr.getY(vertex)
              positions[vertex * 3 + 2] = positionAttr.getZ(vertex)
            }
            sourceMesh.geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3))
          }
          sourceMesh.geometry.applyMatrix4(sourceMesh.matrixWorld)
          if (disposed) return
          const materialName = Array.isArray(sourceMesh.material)
            ? sourceMesh.material.map(m => m.name || '').join(' ')
            : (sourceMesh.material?.name || '')
          const isFoliage = /foliage|leaf|leaves/i.test(materialName)
          // 原模型每株仅约 583 个叶片四边形；第二层旋转并内缩，增加叶冠厚度，
          // 不增加 tree draw call，也不改变树位、树干和碰撞包络。
          const layers = isFoliage ? 2 : 1
          const mesh = new THREE.InstancedMesh(sourceMesh.geometry, sourceMesh.material, count * layers)
          mesh.name = `mango_variant_${variant}_primitive_${sourceMeshes.indexOf(sourceMesh)}`
          mesh.castShadow = true
          mesh.receiveShadow = true
          mesh.instanceMatrix.setUsage(THREE.StaticDrawUsage)
          let instanceIndex = 0
          const instanceColor = new THREE.Color()
          rows.forEach((row, rowIndex) => {
            if (row[1] !== index + 1) return
            const seed = ((rowIndex + 1) * 2654435761) >>> 0
            const variation = ((seed >>> 8) & 1023) / 1023
            for (let layer = 0; layer < layers; layer += 1) {
              // Blender (x,y,z) -> Three (x,z,-y)，平移同样减去 SITE_03。
              position.set(row[2] - home.x, row[4] - home.z - 0.025 - layer * 0.06,
                           -(row[3] - home.y))
              euler.set(0, (row[8] || 0) + (layer ? 1.37 + variation * 0.35 : 0), 0)
              quaternion.setFromEuler(euler)
              const layerScale = layer ? 0.93 + variation * 0.035 : 1
              scale.set(row[5] * layerScale, row[7] * layerScale, row[6] * layerScale)
              matrix.compose(position, quaternion, scale)
              mesh.setMatrixAt(instanceIndex, matrix)
              if (isFoliage) {
                instanceColor.setHSL(0.225 + variation * 0.055,
                                     0.34 + variation * 0.10,
                                     0.79 + variation * 0.10)
                mesh.setColorAt(instanceIndex, instanceColor)
              }
              instanceIndex += 1
            }
          })
          if (sourceMesh.material) {
            const materials = Array.isArray(sourceMesh.material) ? sourceMesh.material : [sourceMesh.material]
            materials.forEach(material => {
              if (isFoliage) {
                // 贴图本身为绿色；实例色只做单株差异，不再整树压暗。
                material.color.set('#ffffff')
                material.roughness = 0.94
                material.metalness = 0
                material.alphaTest = Math.min(material.alphaTest || 0.22, 0.22)
                material.side = THREE.DoubleSide
                crownMaterials.add(material)
              } else if (/bark|trunk/i.test(material.name || '')) {
                // 旧逻辑把所有 map 材质（含树皮/果实）一起染绿，这里只还原树皮。
                material.color.set('#efe3d1')
                material.roughness = 0.96
              }
            })
          }
          mesh.instanceMatrix.needsUpdate = true
          if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true
          mesh.computeBoundingSphere()
          // matrix 已使用 home-relative Three 坐标，必须加入 scene；
          // 若加入再次平移 home 的 world 组，会造成双重 home 偏移。
          scene.add(mesh)
          treeGroups.push(mesh)
        }
      }))
      if (disposed) return
      // 总览林分点只增强林地范围与四区密度，不替代下方 4921 个真实实例。
      const overviewPositions = new Float32Array(rows.length * 3)
      rows.forEach((row, index) => {
        overviewPositions[index * 3] = row[2] - home.x
        overviewPositions[index * 3 + 1] = row[4] - home.z + 1.2
        overviewPositions[index * 3 + 2] = -(row[3] - home.y)
      })
      const overviewTreeGeometry = new THREE.BufferGeometry()
      overviewTreeGeometry.setAttribute('position', new THREE.BufferAttribute(overviewPositions, 3))
      const treeDotCanvas = document.createElement('canvas')
      treeDotCanvas.width = treeDotCanvas.height = 32
      const dotContext = treeDotCanvas.getContext('2d')
      const gradient = dotContext.createRadialGradient(16, 16, 2, 16, 16, 15)
      gradient.addColorStop(0, 'rgba(31,74,38,0.95)')
      gradient.addColorStop(0.65, 'rgba(40,86,43,0.72)')
      gradient.addColorStop(1, 'rgba(40,86,43,0)')
      dotContext.fillStyle = gradient
      dotContext.fillRect(0, 0, 32, 32)
      const treeDotTexture = new THREE.CanvasTexture(treeDotCanvas)
      const overviewTreeMaterial = new THREE.PointsMaterial({
        size: 7.0, sizeAttenuation: false, map: treeDotTexture,
        transparent: true, opacity: 0.82, alphaTest: 0.06,
        depthWrite: false, color: '#365f35',
      })
      const overviewTreePoints = new THREE.Points(overviewTreeGeometry, overviewTreeMaterial)
      overviewTreePoints.name = 'overview_tree_stand_enhancement'
      overviewTreePoints.frustumCulled = false
      scene.add(overviewTreePoints)
      container.dataset.overviewTreePoints = String(rows.length)
      if (!forestOverview && fitTerrainToDirection) {
        // 默认总览对准真实树位分布，而不是被 2km 地形外缘拉远；
        // “全园俯视”仍保留完整地形范围。
        const treeBounds = new THREE.Box3()
        const treePoint = new THREE.Vector3()
        rows.forEach(row => {
          treePoint.set(row[2] - home.x, row[4] - home.z, -(row[3] - home.y))
          treeBounds.expandByPoint(treePoint)
        })
        treeBounds.getCenter(overviewTarget)
        overviewFitDistance = fitTerrainToDirection(overviewDirection, 1.02)
        overviewTopDistance = fitTerrainToDirection(topDirection, 1.02)
        camera.position.copy(overviewTarget).addScaledVector(overviewDirection, overviewFitDistance)
        camera.far = Math.max(8000, overviewFitDistance * 5)
        camera.updateProjectionMatrix()
        controls.target.copy(overviewTarget)
        controls.update()
        forestOverview = true
        container.dataset.overviewFitDistance = overviewFitDistance.toFixed(1)
        container.dataset.overviewFocus = 'tree_instances_bounds'
      }
      setTreeCount(rows.length)
      container.dataset.treeCount = String(rows.length)
      container.dataset.renderedTreeCount = String(rows.length)

      const routeGroup = new THREE.Group()
      scene.add(routeGroup)
      const waypoints = latestRef.current.missionData?.mission?.waypoints_local || []
      if (waypoints.length > 1) {
        const routePoints = waypoints.map(wp => new THREE.Vector3(wp.scene_x, wp.scene_y + 0.35, wp.scene_z))
        routePoints.push(routePoints[0].clone())
        const routeGeometry = new THREE.BufferGeometry().setFromPoints(routePoints)
        const routeLine = new THREE.Line(routeGeometry, new THREE.LineDashedMaterial({
          color: '#657b72', dashSize: 1.0, gapSize: 1.1, linewidth: 1,
          transparent: true, opacity: 0.58, depthWrite: false,
        }))
        routeLine.computeLineDistances()
        routeGroup.add(routeLine)
        const dotGeometry = new THREE.RingGeometry(0.28, 0.38, 20)
        const dotMaterial = new THREE.MeshBasicMaterial({
          color: '#657b72', side: THREE.DoubleSide, transparent: true,
          opacity: 0.78, depthWrite: false,
        })
        waypoints.forEach(wp => {
          const dot = new THREE.Mesh(dotGeometry, dotMaterial)
          dot.rotation.x = -Math.PI / 2
          dot.position.set(wp.scene_x, wp.scene_y + 0.12, wp.scene_z)
          routeGroup.add(dot)
        })
      }
      const legacyPadGroup = new THREE.Group()
      legacyPadGroup.name = 'legacy_main_pad'
      scene.add(legacyPadGroup)
      // V3 使用用户双舱与混凝土基座；旧橙色主坪仅在 V2/历史布局显示。
      if (!layout?.v3) {
        const pad = new THREE.Mesh(
          new THREE.CylinderGeometry(2.5, 2.5, 0.58, 64),
          new THREE.MeshStandardMaterial({ color: '#b86422', roughness: 0.82 }),
        )
        pad.position.y = -0.05
        pad.receiveShadow = true
        pad.castShadow = true
        legacyPadGroup.add(pad)
        const padMarkMaterial = new THREE.MeshStandardMaterial({ color: '#f2f4e9', roughness: 0.85 })
        const padMarks = [
          [-0.48, 0, 0.16, 1.45], [0.48, 0, 0.16, 1.45], [0, 0, 0.96, 0.16],
        ]
        padMarks.forEach(([x, z, width, depth]) => {
          const mark = new THREE.Mesh(new THREE.BoxGeometry(width, 0.008, depth), padMarkMaterial)
          mark.position.set(x, 0.244, z)
          mark.receiveShadow = true
          legacyPadGroup.add(mark)
        })
        const homeRing = new THREE.Mesh(
          new THREE.RingGeometry(2.1, 2.22, 64),
          new THREE.MeshBasicMaterial({ color: '#ffd28c', side: THREE.DoubleSide, transparent: true, opacity: 0.95 }),
        )
        homeRing.rotation.x = -Math.PI / 2
        homeRing.position.y = 0.248
        legacyPadGroup.add(homeRing)
      }

      // 草地是独立增强层：JSON/贴图任一失败都只跳过自身，不影响地形与树。
      const loadGrassOverlay = async () => {
        const { data, base } = await fetchSceneJson('grass_near_home.json')
        const positions = data?.positions
        const uvs = data?.uvs
        if (!Array.isArray(positions) || !Array.isArray(uvs)
          || positions.length < 9 || positions.length % 9 !== 0
          || uvs.length !== positions.length / 3 * 2
          || !positions.every(Number.isFinite) || !uvs.every(Number.isFinite)) {
          throw new Error('草地网格数据无效')
        }
        const textureLoader = new THREE.TextureLoader()
        const textures = {}
        try {
          for (const [key, filename] of Object.entries(GRASS_TEXTURES)) {
            textures[key] = await loadTextureWithFallback(
              textureLoader, [...new Set([base, ...ASSET_BASES])], filename,
            )
          }
        } catch (error) {
          Object.values(textures).forEach(texture => texture.dispose())
          throw error
        }
        Object.entries(textures).forEach(([key, texture]) => {
          texture.wrapS = THREE.RepeatWrapping
          texture.wrapT = THREE.RepeatWrapping
          // UV 已按 2 m/张生成，保持 repeat=(1,1)，不得再次缩放 UV。
          texture.repeat.set(1, 1)
          texture.anisotropy = Math.min(8, renderer.capabilities.getMaxAnisotropy())
          if (key === 'map') texture.colorSpace = THREE.SRGBColorSpace
          else texture.colorSpace = THREE.NoColorSpace
          texture.needsUpdate = true
        })
        const geometry = new THREE.BufferGeometry()
        const converted = new Float32Array(positions.length)
        for (let index = 0; index < positions.length; index += 3) {
          const x = positions[index]
          const y = positions[index + 1]
          const z = positions[index + 2]
          converted[index] = x - home.x
          converted[index + 1] = z - home.z
          converted[index + 2] = -(y - home.y)
        }
        geometry.setAttribute('position', new THREE.BufferAttribute(converted, 3))
        geometry.setAttribute('uv', new THREE.Float32BufferAttribute(uvs, 2))
        const colors = new Float32Array((converted.length / 3) * 3)
        for (let index = 0; index < converted.length; index += 3) {
          const x = positions[index]
          const y = positions[index + 1]
          const variation = 0.98
            + 0.035 * Math.sin(x * 0.19 + Math.sin(y * 0.11) * 2.1)
            + 0.018 * Math.sin(y * 0.31 - x * 0.07)
          colors[index] = variation * 0.96
          colors[index + 1] = variation
          colors[index + 2] = variation * 0.91
        }
        geometry.setAttribute('color', new THREE.BufferAttribute(colors, 3))
        geometry.computeVertexNormals()
        geometry.computeBoundingSphere()
        const material = new THREE.MeshStandardMaterial({
          ...textures,
          roughness: 1,
          metalness: 0,
          vertexColors: true,
          normalScale: new THREE.Vector2(0.55, 0.55),
          polygonOffset: true,
          polygonOffsetFactor: -2,
          polygonOffsetUnits: -2,
        })
        const grass = new THREE.Mesh(geometry, material)
        grass.name = 'grass_near_home_overlay'
        grass.receiveShadow = true
        grass.userData.textureRepeatMeters = 2

        if (Array.isArray(data.blades) && data.blades.length) {
          // 两片交叉窄叶构成一个低面数草簇；全部实例化，避免逐株 draw call。
          const bladePositions = []
          const bladeIndices = []
          const bladeWidth = 0.045
          for (const angle of [0, Math.PI / 2]) {
            const base = bladePositions.length / 3
            const cos = Math.cos(angle)
            const sin = Math.sin(angle)
            const local = [
              [-bladeWidth / 2, 0, 0], [bladeWidth / 2, 0, 0],
              [bladeWidth * 0.05, 1, 0], [-bladeWidth * 0.05, 1, 0],
            ]
            local.forEach(([x, y, z]) => bladePositions.push(
              x * cos + z * sin, y, -x * sin + z * cos,
            ))
            bladeIndices.push(base, base + 1, base + 2, base, base + 2, base + 3)
          }
          const bladeGeometry = new THREE.BufferGeometry()
          bladeGeometry.setAttribute('position', new THREE.Float32BufferAttribute(bladePositions, 3))
          bladeGeometry.setIndex(bladeIndices)
          bladeGeometry.computeVertexNormals()
          const bladeMaterial = new THREE.MeshStandardMaterial({
            color: '#a8b99a', roughness: 1, metalness: 0, side: THREE.DoubleSide,
          })
          const blades = new THREE.InstancedMesh(bladeGeometry, bladeMaterial, data.blades.length)
          const dummy = new THREE.Object3D()
          const tintColor = new THREE.Color()
          data.blades.forEach((row, index) => {
            if (!Array.isArray(row) || row.length < 6 || !row.every(Number.isFinite)) {
              throw new Error('草叶实例数据无效')
            }
            dummy.position.set(row[0] - home.x, row[2] - home.z + 0.012, -(row[1] - home.y))
            dummy.rotation.set(0, row[3], 0)
            dummy.scale.set(row[4] * 0.72, row[4] * 0.52, row[4] * 0.72)
            dummy.updateMatrix()
            blades.setMatrixAt(index, dummy.matrix)
            tintColor.setHSL(0.225 + (1 - row[5]) * 0.02, 0.30, 0.17 + row[5] * 0.045)
            blades.setColorAt(index, tintColor)
          })
          blades.instanceMatrix.needsUpdate = true
          if (blades.instanceColor) blades.instanceColor.needsUpdate = true
          blades.receiveShadow = true
          blades.castShadow = false
          blades.computeBoundingSphere()
          blades.name = 'grass_blades_web_only'
          grass.add(blades)
          container.dataset.grassBladeCount = String(data.blades.length)
        }
        return grass
      }
      let grassLayer = null
      let grassRequested = false
      const ensureGrassOverlay = () => {
        if (grassRequested || disposed) return
        grassRequested = true
        container.dataset.grassOverlay = 'loading'
        loadGrassOverlay().then(grass => {
          if (disposed) {
            disposeObject(grass)
            return
          }
          if (fullTerrain) {
            // v2 完整地形已提供连续草材质；旧 82m 圆网格只保留草叶，隐藏圆边界。
            grass.children.forEach(child => {
              if (!child.isInstancedMesh) child.visible = false
            })
          }
          scene.add(grass)
          grassLayer = grass
          grass.visible = !overviewView
          container.dataset.grassOverlay = 'loaded'
        }).catch(() => {
          if (!disposed) container.dataset.grassOverlay = 'unavailable'
        })
      }
      // 总览首屏不拉近景草叶 JSON；切入非总览视角时由 ensureGrassOverlay 按需加载。
      container.dataset.grassOverlay = 'deferred'

      // 新清单缺失/损坏时 layout=null，继续显示旧 4 个 site。
      if (disposed) {
        controls.dispose()
        disposeObject(scene)
        renderer.dispose()
        renderer.domElement.remove()
        return
      }
      const displayDrones = layout
        ? layout.displays
        : dronesFromLegacySites(manifest?.sites || [], home)
      const infrastructure = new THREE.Group()
      infrastructure.name = layout?.v3 ? 'orchard_v3_dual_docks' : 'orchard_pads_and_stations'
      if (layout?.zones?.length) {
        const concrete = new THREE.MeshStandardMaterial({ color: '#59635b', roughness: 0.94 })
        const marking = new THREE.MeshBasicMaterial({ color: '#eef1df', side: THREE.DoubleSide })
        const stationMaterial = new THREE.MeshStandardMaterial({
          color: '#87958a', roughness: 0.8, transparent: true, opacity: 0.42,
        })
        layout.zones.forEach(zone => {
          const [bx, by] = zone.base
          if (layout.v3) {
            const dockY = zone.pads[0].dock_foundation_top_z - home.z
            const slab = new THREE.Mesh(new THREE.BoxGeometry(4.15, 0.28, 2.85), concrete)
            slab.position.set(bx - home.x, dockY - 0.14, -(by - home.y))
            slab.rotation.y = zone.yaw || 0
            slab.receiveShadow = true
            slab.castShadow = true
            slab.name = `${zone.id}_dock_foundation`
            infrastructure.add(slab)
            zone.pads.forEach(pad => {
              const x = pad.x - home.x
              const y = pad.world_support_top_z - home.z + 0.008
              const z = -(pad.y - home.y)
              const letterH = new THREE.Group()
              const barGeometry = new THREE.BoxGeometry(0.10, 0.008, 0.62)
              for (const dx of [-0.23, 0.23]) {
                const bar = new THREE.Mesh(barGeometry, marking)
                bar.position.x = dx
                letterH.add(bar)
              }
              const cross = new THREE.Mesh(new THREE.BoxGeometry(0.52, 0.008, 0.10), marking)
              letterH.add(cross)
              letterH.position.set(x, y + 0.004, z)
              letterH.rotation.y = pad.yaw || 0
              infrastructure.add(letterH)
              // 泊位轮廓略大于托盘，暗色 M300 在舱内也有清楚的识别边界。
              const bayOutline = new THREE.LineSegments(
                new THREE.EdgesGeometry(new THREE.BoxGeometry(1.34, 0.025, 1.42)),
                new THREE.LineBasicMaterial({
                  color: pad.primary ? '#ffad4d' : '#d8e6d6',
                  transparent: true, opacity: 0.9, depthWrite: false,
                }),
              )
              bayOutline.position.set(x, y + 0.012, z)
              bayOutline.rotation.y = pad.yaw || 0
              bayOutline.name = `${pad.id}_visual_bay_outline`
              infrastructure.add(bayOutline)
            })
            return
          }
          zone.pads.forEach(pad => {
            const x = pad.x - home.x
            const y = pad.pad_top_z - home.z
            const z = -(pad.y - home.y)
            if (!pad.existing_main_pad) {
              const skirtHeight = Math.min(1.2, Math.max(0.32, (pad.pad_top_z - pad.terrain_z) + 0.32))
              const foundation = new THREE.Mesh(new THREE.CylinderGeometry(2.35, 2.48, skirtHeight, 40), concrete)
              foundation.position.set(x, y - skirtHeight / 2 + 0.02, z)
              foundation.receiveShadow = true
              foundation.castShadow = true
              infrastructure.add(foundation)
              const ring = new THREE.Mesh(new THREE.RingGeometry(1.86, 1.98, 48), marking)
              ring.rotation.x = -Math.PI / 2
              ring.position.set(x, y + 0.027, z)
              infrastructure.add(ring)
              const letterH = new THREE.Group()
              const barGeometry = new THREE.BoxGeometry(0.13, 0.012, 0.92)
              for (const dx of [-0.32, 0.32]) {
                const bar = new THREE.Mesh(barGeometry, marking)
                bar.position.x = dx
                letterH.add(bar)
              }
              const cross = new THREE.Mesh(new THREE.BoxGeometry(0.72, 0.012, 0.13), marking)
              letterH.add(cross)
              letterH.position.set(x, y + 0.034, z)
              infrastructure.add(letterH)
            }
          })
          const station = new THREE.Group()
          const roof = new THREE.Mesh(new THREE.BoxGeometry(5.2, 0.16, 3.4), stationMaterial)
          roof.position.y = 2.6
          roof.castShadow = true
          station.add(roof)
          for (const dx of [-2.25, 2.25]) {
            for (const dz of [-1.35, 1.35]) {
              const post = new THREE.Mesh(new THREE.CylinderGeometry(0.055, 0.055, 2.55, 8), concrete)
              post.position.set(dx, 1.28, dz)
              station.add(post)
            }
          }
          station.position.set(bx - home.x + 3.2,
                               (zone.pads[0]?.pad_top_z || home.z) - home.z,
                               -(by - home.y) + 3.2)
          station.name = `${zone.id}_planned_maintenance_interface_NOT_BUILT`
          infrastructure.add(station)
        })
        container.dataset.plannedStationCount = String(layout.v3 ? 0 : layout.zones.length)
        container.dataset.dualDockCount = String(layout.v3 ? layout.zones.length : 0)
      }
      scene.add(infrastructure)
      if (layout.v3) {
        const dockUrl = `${ASSET_ROOT}${layout.dockAsset?.asset || 'mangfei_dual_dock_open_optimized.glb'}?v=${DETAIL_ASSET_VERSION}`
        const dockLoader = new GLTFLoader()
        dockLoader.setMeshoptDecoder(MeshoptDecoder)
        dockLoader.loadAsync(dockUrl).then(gltf => {
          if (disposed) { disposeObject(gltf.scene); return }
          const template = gltf.scene
          template.traverse(obj => {
            if (!obj.isMesh) return
            obj.castShadow = true
            obj.receiveShadow = true
            obj.frustumCulled = true
          })
          layout.zones.forEach(zone => {
            const dock = template.clone(true)
            // clone(true) 共享 geometry/material；不能在某一舱销毁时单独释放。
            dock.userData.sharedTemplate = true
            dock.name = `${zone.id}_${zone.dock.id}`
            dock.position.set(zone.base[0] - home.x,
                              zone.pads[0].dock_foundation_top_z - home.z,
                              -(zone.base[1] - home.y))
            dock.rotation.y = zone.yaw || 0
            dock.userData.chargingImplemented = false
            infrastructure.add(dock)
          })
          container.dataset.dualDockLoaded = 'user_glb_4_instances'
        }).catch(error => {
          if (disposed) return
          console.info('用户双舱 GLB 加载失败，保留基座', error?.message || error)
          container.dataset.dualDockLoaded = 'fallback_slab_only'
        })
      }
      const rotorDrones = []
      const droneLayer = new THREE.Group()
      droneLayer.name = 'all_drone_models'
      scene.add(droneLayer)
      const droneLabels = []
      const labelLayer = document.createElement('div')
      labelLayer.className = 'scene-drone-labels'
      container.appendChild(labelLayer)
      const addDroneLabel = (object, text, live = false, options = {}) => {
        const element = document.createElement('button')
        element.type = 'button'
        element.className = `scene-drone-label${live ? ' live' : ''}`
        element.textContent = text
        element.title = `聚焦 ${text}`
        element.addEventListener('click', () => {
          if (options.zoneId) {
            setView(`zone:${options.zoneId}`)
            return
          }
          const point = object.getWorldPosition(new THREE.Vector3())
          controls.target.copy(point)
          controls.target.y += 0.5
          const offset = new THREE.Vector3(7, 8, 9)
          camera.position.copy(point.clone().add(offset))
          overviewView = false
          zoneFocusView = false
          setViewMode('close')
          setQuality('high')
          controls.update()
        })
        labelLayer.appendChild(element)
        droneLabels.push({
          object, element,
          fullText: text,
          zoneId: options.zoneId || null,
          overviewText: options.overviewText !== undefined ? options.overviewText : text,
          overviewOffset: options.overviewOffset || [0, 0],
        })
      }
      displayDrones.forEach((item, index) => {
        const displayDrone = makeDrone(THREE, true)
        displayDrone.name = item.id
        displayDrone.scale.multiplyScalar(item.scale)
        displayDrone.position.set(item.position.x, item.position.y, item.position.z)
        displayDrone.rotation.y = item.yaw
        displayDrone.userData.droneId = item.id
        displayDrone.userData.dynamic = false
        displayDrone.userData.yaw = item.yaw
        displayDrone.userData.zoneId = item.zoneId
        droneLayer.add(displayDrone)
        addDroneLabel(displayDrone, item.padId || `D${String(index + 1).padStart(2, '0')}`)
        rotorDrones.push(displayDrone)
      })
      container.dataset.droneCount = layout?.v3
        ? String(layout.drones.length) : String(displayDrones.length + 1)
      container.dataset.displayDroneCount = String(layout?.v3 ? 0 : displayDrones.length)
      container.dataset.droneLayout = layout?.v3 ? 'drone_layout_v3.json'
        : layout?.zones?.length === 4 ? 'drone_layout_v2.json' : 'legacy_sites'
      container.dataset.zoneCount = String(layout?.zones?.length || 0)
      container.dataset.padIds = layout?.zones?.flatMap(zone =>
        zone.pads?.map(pad => pad.id) || []).join(',') || ''
      container.dataset.zonePadMap = JSON.stringify(Object.fromEntries(
        (layout?.zones || []).map(zone => [zone.id, zone.pads?.map(pad => pad.id) || []])))
      container.dataset.droneIds = layout?.v3
        ? layout.drones.map(item => item.id).join(',')
        : [...displayDrones.map(item => item.id), layout?.dynamic?.id || 'uav_live_01'].join(',')
      container.dataset.grassRepeatMeters = '2'

      let hasPose = false
      let showInitialDrone = Boolean(layout?.dynamic)
      let lastRunId = ''
      let lastYaw = layout?.dynamic?.yaw || 0
      const drone = makeDrone(THREE)
      drone.name = layout?.dynamic?.id || 'uav_live_01'
      drone.userData.droneId = drone.name
      drone.userData.dynamic = true
      drone.userData.v3Dock = Boolean(layout?.v3)
      if (layout?.dynamic) {
        const initial = layout.dynamic.position
        drone.position.set(initial.x, initial.y, initial.z)
        drone.rotation.y = lastYaw
      }
      droneLayer.add(drone)
      addDroneLabel(drone, layout?.dynamic?.padId || 'PX4', true, {
        zoneId: layout?.dynamic?.zoneId,
        overviewText: layout?.dynamic?.zoneId
          ? `${layout.dynamic.zoneId} · ${layout.dynamic.padId?.slice(-2) || '01'}/02` : '',
        overviewOffset: [0, 0],
      })
      rotorDrones.push(drone)
      if (layout.v3) {
        layout.staticTargets.forEach(item => {
          const target = makeDrone(THREE, true)
          target.name = item.id
          target.position.set(item.position.x, item.position.y, item.position.z)
          target.rotation.y = item.yaw || 0
          target.userData.droneId = item.id
          target.userData.dynamic = false
          target.userData.v3Dock = true
          target.userData.px4Instance = item.px4Instance
          target.userData.yaw = item.yaw || 0
          droneLayer.add(target)
          addDroneLabel(target, item.padId || item.id, false, {
            zoneId: item.zoneId,
            overviewText: ['03', '05', '07'].includes(item.padId?.slice(-2))
              ? `${item.zoneId} · ${item.padId.slice(-2)}/${String(Number(item.padId.slice(-2)) + 1).padStart(2, '0')}`
              : '',
            overviewOffset: [0, 0],
          })
          rotorDrones.push(target)
        })
      }

      // 可选精细 M300：仅用于实时主机位，失败时保留上面的低模。
      // ?drone=simple 可强制关闭；默认加载一次，7 个远端机位仍使用低模。
      const detailedDroneRequested = new URLSearchParams(window.location.search).get('drone') !== 'simple'
      const disposeDetailedDrones = []
      if (detailedDroneRequested) {
        const detailedUrl = `${ASSET_ROOT}m300_animated.glb?v=${DETAIL_ASSET_VERSION}`
        const detailedLoader = new GLTFLoader()
        // 优化后的 M300 使用 EXT_meshopt_compression；Three 自带解码器，无需外部 WASM 文件。
        detailedLoader.setMeshoptDecoder(MeshoptDecoder)
        detailedLoader.loadAsync(detailedUrl).then(gltf => {
          if (disposed) { disposeObject(gltf.scene); return }
          // Skeleton/动画剪辑可共享；每个 host 克隆场景并创建独立 mixer。
          const hosts = [drone, ...(layout.v3 ? layout.staticTargets.map(item =>
            scene.getObjectByName(item.id)).filter(Boolean) : [])]
          hosts.forEach(host => {
            const model = gltf.scene.clone(true)
            const clips = gltf.animations
            const fakeGltf = { scene: model, animations: clips }
            const dispose = installDetailedDrone(THREE, host, fakeGltf)
            disposeDetailedDrones.push(dispose)
          })
          container.dataset.detailedDrone = `m300_loaded_${hosts.length}`
        }).catch(error => {
          if (disposed) return
          console.info('精细 M300 不可用，保留程序化无人机', error?.message || error)
          container.dataset.detailedDrone = 'fallback_simple'
        })
      } else {
        container.dataset.detailedDrone = 'simple_requested'
      }
      drone.userData.disposeDetailedDrone = () => {
        disposeDetailedDrones.splice(0).forEach(dispose => dispose?.())
      }
      const labelProjection = new THREE.Vector3()
      const droneTarget = new THREE.Vector3()

      const trackGeometry = new THREE.BufferGeometry()
      const trackPositions = new Float32Array(6000 * 3)
      trackGeometry.setAttribute('position', new THREE.BufferAttribute(trackPositions, 3).setUsage(THREE.DynamicDrawUsage))
      trackGeometry.setDrawRange(0, 0)
      const trackLine = new THREE.Line(trackGeometry, new THREE.LineBasicMaterial({ color: '#ef7d22', transparent: true, opacity: 0.96 }))
      trackLine.frustumCulled = false
      scene.add(trackLine)
      let renderedTrack = null

      const resize = () => {
        const width = container.clientWidth || 800
        const height = container.clientHeight || 480
        renderer.setSize(width, height, false)
        overviewLineMaterials.forEach(material => material.resolution.set(width, height))
        camera.aspect = width / height
        camera.updateProjectionMatrix()
      }
      resize()
      const observer = new ResizeObserver(resize)
      observer.observe(container)
      const clock = new THREE.Clock()
      let frame = 0
      let fpsFrames = 0
      let fpsLast = performance.now()
      const animate = () => {
        frame = requestAnimationFrame(animate)
        const delta = Math.min(0.08, clock.getDelta())
        if (qualityRef.current !== currentQuality) applyQuality(qualityRef.current)
        const current = latestRef.current
        const currentLayers = layersRef.current
        treeGroups.forEach(group => {
          group.visible = currentLayers.trees && (!overviewView || currentQuality === 'high')
        })
        if (overviewTreePoints) overviewTreePoints.visible = currentLayers.trees && overviewView
        crownMaterials.forEach(material => {
          //  Z 区近景树冠半透明，避免前景枝叶遮住双舱；树干保持不透明。
          const targetOpacity = zoneFocusView ? 0.38 : 1.0
          const nextOpacity = material.opacity + (targetOpacity - material.opacity)
            * (1 - Math.exp(-delta * 8))
          material.opacity = nextOpacity
          const transparent = nextOpacity < 0.99
          if (material.transparent !== transparent) {
            material.transparent = transparent
            material.depthWrite = !transparent
            material.needsUpdate = true
          }
        })
        if (pathGroup) {
          pathGroup.visible = currentLayers.roads && !overviewView
          pathGroup.children.forEach(mesh => {
            // 近景关闭深度测试后必须最后绘制；否则不透明地形可能随后覆盖路面。
            mesh.renderOrder = overviewView ? 20 : 25
          })
        }
        overviewRoadLines.visible = currentLayers.roads && overviewView
        overviewLineMaterials.forEach(material => {
          material.depthTest = !overviewView
        })
        roadMaterials.forEach(material => {
          // 总览以地图方式显示路网；近景必须进行深度测试，否则路面会画到
          // 舱体、基座和无人机上面。贴地 polygonOffset 只负责避免 z-fighting。
          material.depthTest = !overviewView ? true : false
          material.depthWrite = !overviewView
        })
        if (currentLayers.roads) {
          environment.scene.traverse(obj => {
            if (obj.userData.legacyRoad) obj.visible = pathGroup ? false : currentLayers.roads
          })
        } else {
          environment.scene.traverse(obj => {
            if (obj.userData.legacyRoad) obj.visible = false
          })
        }
        routeGroup.visible = currentLayers.route
        infrastructure.visible = currentLayers.docks
        legacyPadGroup.visible = currentLayers.docks
        droneLayer.visible = currentLayers.drones
        rotorDrones.forEach(item => {
          // 远景用 HTML 机位标签，不绘制 8 个高模；近景/Z 区检查时恢复。
          item.visible = currentLayers.drones && !overviewView
        })
        if (grassLayer) grassLayer.visible = !overviewView

        const nextTrack = current.track
        if (nextTrack && nextTrack.points && nextTrack !== renderedTrack) {
          renderedTrack = nextTrack
          const points = nextTrack.points.slice(-6000)
          points.forEach((point, index) => {
            trackPositions[index * 3] = point.x
            trackPositions[index * 3 + 1] = point.y + 0.22
            trackPositions[index * 3 + 2] = point.z
          })
          trackGeometry.attributes.position.needsUpdate = true
          trackGeometry.setDrawRange(0, points.length)
          if (nextTrack.runId !== lastRunId) {
            lastRunId = nextTrack.runId
            hasPose = false
            showInitialDrone = false
            drone.visible = false
            container.dataset.runId = lastRunId
          }
        }
        const pose = readFreshScenePose(current.status, current.stale)
        if (pose) {
          droneTarget.set(pose.scene_x, pose.scene_y, pose.scene_z)
          if (!hasPose) {
            drone.position.copy(droneTarget)
            showInitialDrone = false
            hasPose = true
          } else {
            drone.position.lerp(droneTarget, 1 - Math.exp(-delta * 9))
          }
          const targetYaw = Number.isFinite(pose.scene_y_rad) ? pose.scene_y_rad : lastYaw
          let difference = targetYaw - lastYaw
          difference = Math.atan2(Math.sin(difference), Math.cos(difference))
          lastYaw += difference * Math.min(1, delta * 10)
          drone.rotation.y = lastYaw
          container.dataset.odomSeq = String(current.status?.odom_seq ?? '')
          container.dataset.pose = `${pose.scene_x.toFixed(3)},${pose.scene_y.toFixed(3)},${pose.scene_z.toFixed(3)}`
          container.dataset.dronePoseMode = 'live_fresh'
        } else if (current.stale && layout?.dynamic) {
          // 过期缓存只用于轨迹/面板回顾，不把上一局落地高度继续套到模型上。
          // 离线状态回到统一清单的 home 停泊位；恢复新鲜遥测后立即切回。
          const initial = layout.dynamic.position
          drone.position.lerp(new THREE.Vector3(initial.x, initial.y, initial.z),
                               1 - Math.exp(-delta * 5))
          if (!hasPose) drone.position.set(initial.x, initial.y, initial.z)
          hasPose = false
          showInitialDrone = true
          drone.rotation.y = layout.dynamic.yaw || 0
          lastYaw = drone.rotation.y
          container.dataset.dronePoseMode = 'offline_home'
        } else {
          container.dataset.dronePoseMode = hasPose ? 'live_pending' : 'home'
        }
        let fleetFresh = 0
        if (layout.v3) {
          const rows = current.fleet?.drones || []
          layout.staticTargets.forEach(item => {
            const target = scene.getObjectByName(item.id)
            if (!target) return
            const row = rows.find(candidate => candidate.drone_id === item.id)
            const fresh = row?.connected === true && !row.status_stale && !row.cache_stale
              && row.odom_fresh !== false
              && Array.isArray(row.position_ned) && Array.isArray(row.home_ned)
            if (!fresh) {
              target.userData.fleetStale = Boolean(row)
              return
            }
            let x = null; let y = null; let z = null; let yaw = item.yaw || 0
            const zone = layout.zones.find(candidate => candidate.id === item.zoneId)
            const pad = zone?.pads?.find(candidate => candidate.id === item.padId)
            const pose = row.scene_pose
            if (pose?.frame === 'relative_home_enu_three_yup') {
              x = pose.scene_x; y = pose.scene_y; z = pose.scene_z
              if (Number.isFinite(pose.scene_y_rad)) yaw = pose.scene_y_rad
            } else if (row.position_ned.every(Number.isFinite)
                       && row.home_ned.every(Number.isFinite) && pad) {
              const north = row.position_ned[0] - row.home_ned[0]
              const east = row.position_ned[1] - row.home_ned[1]
              const up = -(row.position_ned[2] - row.home_ned[2])
              x = pad.x - home.x + east
              z = -(pad.y - home.y) - north
              y = pad.world_support_top_z - home.z + up
            }
            if ([x, y, z].every(Number.isFinite)) {
              target.position.lerp(new THREE.Vector3(x, y, z), 1 - Math.exp(-delta * 8))
              let difference = yaw - target.rotation.y
              difference = Math.atan2(Math.sin(difference), Math.cos(difference))
              target.rotation.y += difference * Math.min(1, delta * 8)
              target.userData.fleetStale = false
              fleetFresh += 1
            }
          })
        }
        if (frame % 12 === 0) container.dataset.fleetPoseDriven = String(fleetFresh)
        // 启动前/离线展示布局 home；新 run 尚无有效位姿时不沿用上一局位置。
        drone.visible = (hasPose || showInitialDrone) && !overviewView && currentLayers.drones
        rotorDrones.forEach(item => {
          const speed = rotorSpeedFor(current.status, item.userData.dynamic === true)
          if (item.userData.animationMixer) {
            // 用户 GLB 自带动画剪辑；不要同时手工叠加同一组旋翼旋转。
            item.userData.animationMixer.timeScale = Math.max(0.05, speed / 18)
            item.userData.animationMixer.update(delta)
          } else {
            item.userData.rotors.forEach((rotor, index) => {
              const direction = index % 2 ? -1 : 1
              rotor.rotation.y += delta * speed * direction
              if (rotor.userData.blur) {
                rotor.userData.blur.material.opacity = speed > 5 ? 0.18 : 0.075
              }
            })
          }
        })
        if (frame % 12 === 0) {
          const firstMixer = rotorDrones.find(item => item.userData.animationMixer)
          const first = firstMixer?.userData.rotors?.[0] || rotorDrones[0]?.userData.rotors?.[0]
          if (first) container.dataset.rotorAngle = first.rotation.y.toFixed(4)
          container.dataset.animatedDroneCount = String(
            rotorDrones.filter(item => item.userData.animationMixer).length)
        }
        if (followRef.current && hasPose) {
          const shift = drone.position.clone().add(new THREE.Vector3(0, 1.2, 0)).sub(controls.target)
          controls.target.add(shift)
          camera.position.add(shift)
        }
        const cameraDistance = camera.position.distanceTo(controls.target)
        if (overviewView && cameraDistance < 420) {
          overviewView = false
          zoneFocusView = false
          setViewMode('close')
          setQuality('high')
        } else if (!overviewView && cameraDistance > 950) {
          overviewView = true
          zoneFocusView = false
          setViewMode('overview')
          setQuality('smooth')
        }
        if (!overviewView) ensureGrassOverlay()
        controls.update()
        if (frame % 2 === 0) {
          const width = container.clientWidth || 800
          const height = container.clientHeight || 480
          const occupied = []
          let visibleLabels = 0
          droneLabels.forEach(label => {
            const { object, element, fullText, zoneId, overviewText, overviewOffset } = label
            if (overviewView && !overviewText) {
              element.style.display = 'none'
              return
            }
            object.getWorldPosition(labelProjection)
            labelProjection.y += 1.05
            labelProjection.project(camera)
            if ((!overviewView && !object.visible) || !currentLayers.drones || labelProjection.z > 1
              || Math.abs(labelProjection.x) > 1.08 || Math.abs(labelProjection.y) > 1.08) {
              element.style.display = 'none'
              return
            }
            const labelText = overviewView ? overviewText : fullText
            const labelWidth = overviewView ? 72 : (element.classList.contains('live') ? 48 : 42)
            if (element.textContent !== labelText) element.textContent = labelText
            element.classList.toggle('overview-cluster', overviewView)
            element.title = overviewView && zoneId ? `进入 ${zoneId} 双舱与机位近景` : `聚焦 ${fullText}`
            const baseX = (labelProjection.x * 0.5 + 0.5) * width + (overviewView ? overviewOffset[0] : 0)
            const baseY = (-labelProjection.y * 0.5 + 0.5) * height + (overviewView ? overviewOffset[1] : 0)
            const candidates = [
              [baseX, baseY - 31], [baseX, baseY - 58],
              [baseX + 54, baseY - 20], [baseX - 54, baseY - 20],
              [baseX, baseY + 18],
            ]
            let placed = null
            for (const [x, y] of candidates) {
              const rect = { x: x - labelWidth / 2, y: y - 11, w: labelWidth, h: 22 }
              if (rect.x < 8 || rect.x + rect.w > width - 8 || rect.y < 48 || rect.y + rect.h > height - 12) continue
              const overlap = occupied.some(other => rect.x < other.x + other.w
                && rect.x + rect.w > other.x && rect.y < other.y + other.h
                && rect.y + rect.h > other.y)
              if (!overlap) {
                placed = { x, y, rect }
                break
              }
            }
            if (!placed) {
              element.style.display = 'none'
              return
            }
            occupied.push(placed.rect)
            element.style.display = ''
            element.style.transform = `translate(-50%, -50%) translate(${placed.x.toFixed(1)}px, ${placed.y.toFixed(1)}px)`
            visibleLabels += 1
          })
          container.dataset.visibleDroneLabels = String(visibleLabels)
        }
        renderer.render(scene, camera)
        fpsFrames += 1
        const now = performance.now()
        if (now - fpsLast >= 1000) {
          setFps(Math.round(fpsFrames * 1000 / (now - fpsLast)))
          container.dataset.fps = String(Math.round(fpsFrames * 1000 / (now - fpsLast)))
          fpsFrames = 0
          fpsLast = now
        }
      }
      animate()
      setLoading(false)

      const setView = mode => {
        followRef.current = false
        setFollow(false)
        setViewMode(mode)
        overviewView = mode === 'overview' || mode === 'roads' || mode === 'top'
        zoneFocusView = String(mode).startsWith('zone:')
        setQuality(overviewView ? 'smooth' : 'high')
        if (!overviewView) ensureGrassOverlay()
        if (mode === 'overview' || mode === 'roads') {
          camera.position.copy(overviewTarget).addScaledVector(overviewDirection, overviewFitDistance)
          controls.target.copy(overviewTarget)
          if (mode === 'roads') {
            setLayers(current => ({ ...current, trees: false, roads: true }))
          }
        } else if (mode === 'top') {
          camera.position.copy(overviewTarget).addScaledVector(topDirection, overviewTopDistance)
          controls.target.copy(overviewTarget)
        } else if (mode === 'route') {
          camera.position.set(73, 64, 76)
          controls.target.set(3, 4, 3)
        } else if (mode === 'close') {
          camera.position.copy(closeTarget).add(closePosition)
          controls.target.copy(closeTarget)
        } else if (String(mode).startsWith('zone:')) {
          const zoneId = String(mode).slice(5)
          const zone = layout?.zones?.find(item => item.id === zoneId)
          const pad = zone?.pads?.[0]
          if (pad) {
            const target = new THREE.Vector3(
              (layout.v3 ? zone.base[0] : pad.x) - home.x,
              (pad.world_support_top_z ?? pad.pad_top_z) - home.z + 0.8,
              -((layout.v3 ? zone.base[1] : pad.y) - home.y))
            if (layout.v3) {
              // Blender 局部 -Y 在 Three 中为 +Z；旋转 yaw 后，舱前方向是
              // (sin(yaw), cos(yaw))。旧公式 X 分量符号相反，Z2/Z4 会从舱后看。
              const yaw = zone.yaw || 0
              const front = new THREE.Vector3(Math.sin(yaw), 0, Math.cos(yaw))
              const side = new THREE.Vector3(Math.cos(yaw), 0, -Math.sin(yaw))
              target.addScaledVector(front, 0.85)
              target.y -= 0.25
              camera.position.copy(target)
                .addScaledVector(front, 10.0)
                .addScaledVector(side, 3.2)
              camera.position.y += 7.0
              container.dataset.zoneView = JSON.stringify({
                zone: zoneId, yaw, front: [front.x, front.z],
              })
            } else {
              camera.position.copy(target).add(new THREE.Vector3(42, 48, 52))
            }
            controls.target.copy(target)
          }
        } else {
          camera.position.copy(homeTarget).add(homePosition)
          controls.target.copy(homeTarget)
        }
        controls.update()
      }
      runtime = {
        setView,
        zoom(factor) {
          const offset = camera.position.clone().sub(controls.target).multiplyScalar(factor)
          camera.position.copy(controls.target).add(offset)
          controls.update()
        },
        dispose() {
          disposed = true
          cancelAnimationFrame(frame)
          observer.disconnect()
          controls.dispose()
          drone.userData.disposeDetailedDrone?.()
          disposeObject(scene)
          renderer.dispose()
          renderer.domElement.remove()
          labelLayer.remove()
        },
      }
      runtimeRef.current = runtime
    }).catch(err => {
      if (disposed) return
      setError(err?.message || '三维场景加载失败')
      setLoading(false)
    })
    return () => {
      disposed = true
      runtime?.dispose()
      runtimeRef.current = null
    }
    // 初始化只依赖静态场景；状态全部经 latestRef 流入。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const changeView = mode => {
    runtimeRef.current?.setView(mode)
  }
  const toggleLayer = key => {
    setLayers(current => ({ ...current, [key]: !current[key] }))
  }
  const toggleFollow = () => {
    const next = !follow
    setFollow(next)
    followRef.current = next
    if (next) {
      runtimeRef.current?.setView('home')
      setViewMode('follow')
    }
  }

  return <div className="live-orchard-scene" data-testid="live-orchard-scene" data-stale={stale ? 'true' : 'false'}>
    <div className="scene-canvas" ref={mountRef} />
    {loading && <div className="scene-loading"><LoaderCircle size={20} className="spin" />正在加载地形与实例化芒果树…</div>}
    {error && <div className="scene-error">场景加载失败：{error}</div>}
    <div className="scene-top-left">
      <span className="scene-label"><i className={stale ? 'stale' : ''} />{treeCount ? treeCount.toLocaleString() : '…'} 株 · {liveOrchard.zones ?? '—'} 区 / {liveOrchard.drones ?? '—'} 独立 PX4 机位</span>
      <small>合成果园，非真实测绘；未连接机位显示静态占位，飞控在线/预检状态以下方机队面板为准</small>
    </div>
    <div className="live-scene-state" data-testid="live-scene-flight-state">
      <span>STATE</span><strong>{status?.connected ? (status.mission_state || 'UNKNOWN') : 'OFFLINE'}</strong>
      <small>{status?.run_id ? `${status.connected ? '' : 'CACHED '}${status.run_id}` : '等待 SITL 状态'}</small>
    </div>
    <div className="scene-tools">
      <button title="放大" onClick={() => runtimeRef.current?.zoom(0.84)}><Plus size={17} /></button>
      <button title="缩小" onClick={() => runtimeRef.current?.zoom(1.19)}><Minus size={17} /></button>
      <button title="全园总览（完整约 2 km 地形与道路网）" className={view === 'overview' ? 'active' : ''} onClick={() => changeView('overview')}><Box size={16} /></button>
      <button title="主作业区视角" className={view === 'home' ? 'active' : ''} onClick={() => changeView('home')}><RotateCcw size={16} /></button>
      <button title="机群近景" className={view === 'close' ? 'active' : ''} onClick={() => changeView('close')}><Focus size={16} /></button>
      <button title={`${liveOrchard.waypoints ?? '—'} 点演示航线近景`} className={view === 'route' ? 'active' : ''} onClick={() => changeView('route')}><RouteIcon size={16} /></button>
      <button title="道路网总览（自动隐藏树冠）" className={view === 'roads' ? 'active' : ''} onClick={() => changeView('roads')}><RouteIcon size={16} /></button>
      <button title="全园俯视" className={view === 'top' ? 'active' : ''} onClick={() => changeView('top')}><Box size={16} /></button>
      {['Z1', 'Z2', 'Z3', 'Z4'].map(zone => (
        <button key={zone} title={`查看作业区 ${zone}`} onClick={() => changeView(`zone:${zone}`)}>{zone}</button>
      ))}
      <button title={follow ? '退出跟随飞机' : '跟随飞机'} className={follow ? 'active' : ''} onClick={toggleFollow}>{follow ? <VideoOff size={16} /> : <Video size={16} />}</button>
      <button title={quality === 'high' ? '切换为流畅画质（降低分辨率并关闭实时阴影）' : '切换为高清画质（恢复像素比与实时阴影）'}
        className={`scene-quality ${quality === 'high' ? 'active' : ''}`}
        aria-label={quality === 'high' ? '当前高清，点击切换流畅画质' : '当前流畅，点击切换高清画质'}
        aria-pressed={quality === 'high'}
        onClick={() => setQuality(value => value === 'high' ? 'smooth' : 'high')}>
        {quality === 'high' ? 'HD' : '流畅'}
      </button>
    </div>
    <div className="live-scene-legend">
      <span><i className="legend-drone" />{liveOrchard.zones ?? '—'} 双舱 / {liveOrchard.pads ?? '—'} 个 M300 PX4 目标机位</span>
      <span title="Z1 中心维修站、Z2–Z4 电力/通信接口仅为规划预留；充电、干燥、换电和维修均未接入控制">维修/接口：规划未建设</span>
      <span><i className="legend-route" />{liveOrchard.waypoints ?? '—'} 点演示航线</span>
      <label><input type="checkbox" checked={layers.trees} onChange={() => toggleLayer('trees')} />树冠</label>
      <label><input type="checkbox" checked={layers.roads} onChange={() => toggleLayer('roads')} />道路</label>
      <label><input type="checkbox" checked={layers.route} onChange={() => toggleLayer('route')} />航线</label>
      <label><input type="checkbox" checked={layers.docks} onChange={() => toggleLayer('docks')} />停机坪</label>
      <label><input type="checkbox" checked={layers.drones} onChange={() => toggleLayer('drones')} />无人机</label>
    </div>
    <div className="scene-scale"><span>{treeCount ? `${treeCount.toLocaleString()} 株已实例化` : '正在读取树位'}</span><small>home 为原点 · ENU → Three Y-up{fps ? ` · ${fps} FPS` : ''}</small></div>
    <div className="scene-compass" aria-hidden="true"><span>N</span><i /></div>
  </div>
}
