import React, { useEffect, useRef, useState } from 'react'
import {
  Box, Crosshair, LoaderCircle, Minus, Plus, RotateCcw, Route as RouteIcon,
  Video, VideoOff, Focus,
} from 'lucide-react'
import { readFreshScenePose } from '../liveTelemetry.js'
import {
  dronesFromLegacySites, normalizeDroneLayout, rotorSpeedFor,
} from '../droneLayout.js'

const ASSET_ROOT = '/live-orchard/'
const ASSET_BASES = [ASSET_ROOT, '/assets/']
// 旧版静态服务器曾把缺失资源回退为 index.html 并长缓存；更换 URL 以绕过该缓存。
const DETAIL_ASSET_VERSION = 'orchard-detail-20261215-c'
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

function disposeObject(root) {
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
export default function LiveOrchardScene({ status, track, missionData, stale = false }) {
  const mountRef = useRef(null)
  const runtimeRef = useRef(null)
  const latestRef = useRef({ status, track, missionData, stale })
  latestRef.current = { status, track, missionData, stale }
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [treeCount, setTreeCount] = useState(0)
  const [view, setView] = useState('home')
  const [follow, setFollow] = useState(false)
  const [quality, setQuality] = useState('high')
  const [fps, setFps] = useState(0)
  const [layers, setLayers] = useState({ trees: true, route: true })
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
    ]).then(async ([THREE, { OrbitControls }, { GLTFLoader }]) => {
      if (disposed || !mountRef.current) return
      const container = mountRef.current
      const manifest = latestRef.current.missionData?.manifest
      const home = manifest?.home_site || { x: 14.960386, y: -15.149575, z: 0.321289 }
      const layoutPromise = fetchSceneJson('drone_layout.json')
        .then(({ data }) => normalizeDroneLayout(data, home))
        .catch(() => null)
      const scene = new THREE.Scene()
      scene.background = new THREE.Color('#dfe9e4')
      scene.fog = new THREE.FogExp2('#dfe9e4', 0.0032)
      const camera = new THREE.PerspectiveCamera(43, 1, 0.15, 2600)
      const homePosition = new THREE.Vector3(18, 17, 23)
      const homeTarget = new THREE.Vector3(1.0, 0.8, -3.0)
      const closePosition = new THREE.Vector3(12.0, 38.0, 26.0)
      const closeTarget = new THREE.Vector3(1.0, 0.7, -3.0)
      camera.position.copy(homeTarget).add(homePosition)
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
      container.appendChild(renderer.domElement)
      const controls = new OrbitControls(camera, renderer.domElement)
      controls.target.copy(homeTarget)
      controls.enableDamping = true
      controls.dampingFactor = 0.075
      controls.minDistance = 4
      controls.maxDistance = 360
      controls.maxPolarAngle = Math.PI * 0.49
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

      const world = new THREE.Group()
      world.position.set(-home.x, -home.z, home.y)
      scene.add(world)
      const loader = new GLTFLoader()
      const environment = await loader.loadAsync(`${ASSET_ROOT}orchard_environment.glb`)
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
          }
          obj.material.roughness = Math.max(0.82, obj.material.roughness ?? 0.9)
        }
      })
      world.add(environment.scene)

      const instances = await fetch(`${ASSET_ROOT}tree_instances.json`, { cache: 'force-cache' })
      if (!instances.ok) throw new Error(`树位数据 HTTP ${instances.status}`)
      const rows = await instances.json()
      const counts = { 1: 0, 2: 0, 3: 0, 4: 0, 5: 0 }
      rows.forEach(row => { counts[row[1]] = (counts[row[1]] || 0) + 1 })
      const treeGroups = []
      const matrix = new THREE.Matrix4()
      const position = new THREE.Vector3()
      const quaternion = new THREE.Quaternion()
      const scale = new THREE.Vector3()
      const euler = new THREE.Euler()
      await Promise.all(VARIANTS.map(async (variant, index) => {
        const gltf = await loader.loadAsync(`${ASSET_ROOT}mango_variant_${variant}.glb`)
        const sourceMeshes = []
        gltf.scene.traverse(obj => { if (obj.isMesh) sourceMeshes.push(obj) })
        if (!sourceMeshes.length) throw new Error(`树木变体 ${variant} 没有网格`)
        const count = counts[index + 1] || 0
        for (const sourceMesh of sourceMeshes) {
          // 一个 glTF mesh 可能拆成树干/枝叶等多个 primitive，必须全部实例化。
          sourceMesh.updateWorldMatrix(true, false)
          sourceMesh.geometry.applyMatrix4(sourceMesh.matrixWorld)
          if (disposed) return
          const mesh = new THREE.InstancedMesh(sourceMesh.geometry, sourceMesh.material, count)
          mesh.name = `mango_variant_${variant}_primitive_${sourceMeshes.indexOf(sourceMesh)}`
          mesh.castShadow = true
          mesh.receiveShadow = true
          mesh.instanceMatrix.setUsage(THREE.StaticDrawUsage)
          let instanceIndex = 0
          for (const row of rows) {
            if (row[1] !== index + 1) continue
            // Blender (x,y,z) -> Three (x,z,-y)，平移同样减去 SITE_03。
            position.set(row[2] - home.x, row[4] - home.z - 0.025, -(row[3] - home.y))
            euler.set(0, row[8] || 0, 0)
            quaternion.setFromEuler(euler)
            scale.set(row[5], row[7], row[6])
            matrix.compose(position, quaternion, scale)
            mesh.setMatrixAt(instanceIndex++, matrix)
          }
          // 保留树叶贴图，仅轻微压暗/降低饱和，避免 5 个变体都呈同一种亮绿。
          if (sourceMesh.material) {
            const materials = Array.isArray(sourceMesh.material) ? sourceMesh.material : [sourceMesh.material]
            materials.forEach(material => {
              if (material.map || /leaf|leaves|foliage/i.test(material.name || '')) {
                material.color.set(index % 2 ? '#dce5d2' : '#cbdac4')
                material.roughness = Math.max(0.88, material.roughness ?? 0.9)
              }
            })
          }
          mesh.instanceMatrix.needsUpdate = true
          mesh.computeBoundingSphere()
          world.add(mesh)
          treeGroups.push(mesh)
        }
      }))
      if (disposed) return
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
      // 与 Gazebo site_03_flight_pad 一致：顶面 home_z+0.24、厚 0.58m。
      const pad = new THREE.Mesh(
        new THREE.CylinderGeometry(2.5, 2.5, 0.58, 64),
        new THREE.MeshStandardMaterial({ color: '#b86422', roughness: 0.82 }),
      )
      pad.position.y = -0.05
      pad.receiveShadow = true
      pad.castShadow = true
      scene.add(pad)
      const padMarkMaterial = new THREE.MeshStandardMaterial({ color: '#f2f4e9', roughness: 0.85 })
      const padMarks = [
        [-0.48, 0, 0.16, 1.45], [0.48, 0, 0.16, 1.45], [0, 0, 0.96, 0.16],
      ]
      padMarks.forEach(([x, z, width, depth]) => {
        const mark = new THREE.Mesh(new THREE.BoxGeometry(width, 0.008, depth), padMarkMaterial)
        mark.position.set(x, 0.244, z)
        mark.receiveShadow = true
        scene.add(mark)
      })
      const homeRing = new THREE.Mesh(
        new THREE.RingGeometry(2.1, 2.22, 64),
        new THREE.MeshBasicMaterial({ color: '#ffd28c', side: THREE.DoubleSide, transparent: true, opacity: 0.95 }),
      )
      homeRing.rotation.x = -Math.PI / 2
      homeRing.position.y = 0.248
      scene.add(homeRing)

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
          const bladeWidth = 0.075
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
            color: '#ffffff', roughness: 0.96, metalness: 0, side: THREE.DoubleSide,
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
            dummy.scale.setScalar(row[4])
            dummy.updateMatrix()
            blades.setMatrixAt(index, dummy.matrix)
            tintColor.setHSL(0.215 + (1 - row[5]) * 0.025, 0.43, 0.235 + row[5] * 0.07)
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
      loadGrassOverlay().then(grass => {
        if (disposed) {
          disposeObject(grass)
          return
        }
        scene.add(grass)
        container.dataset.grassOverlay = 'loaded'
      }).catch(() => {
        if (!disposed) container.dataset.grassOverlay = 'unavailable'
      })

      // 新清单缺失/损坏时 layout=null，继续显示旧 4 个 site。
      const layout = await layoutPromise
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
      const rotorDrones = []
      const droneLabels = []
      const labelLayer = document.createElement('div')
      labelLayer.className = 'scene-drone-labels'
      container.appendChild(labelLayer)
      const addDroneLabel = (object, text, live = false) => {
        const element = document.createElement('button')
        element.type = 'button'
        element.className = `scene-drone-label${live ? ' live' : ''}`
        element.textContent = text
        element.title = `聚焦 ${text}`
        element.addEventListener('click', () => {
          const point = object.getWorldPosition(new THREE.Vector3())
          controls.target.copy(point)
          controls.target.y += 0.5
          const offset = new THREE.Vector3(7, 8, 9)
          camera.position.copy(point.clone().add(offset))
          controls.update()
        })
        labelLayer.appendChild(element)
        droneLabels.push({ object, element })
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
        scene.add(displayDrone)
        addDroneLabel(displayDrone, `D${String(index + 1).padStart(2, '0')}`)
        rotorDrones.push(displayDrone)
      })
      container.dataset.droneCount = String(displayDrones.length + 1)
      container.dataset.displayDroneCount = String(displayDrones.length)
      container.dataset.droneLayout = layout ? 'drone_layout.json' : 'legacy_sites'
      container.dataset.droneIds = [
        ...displayDrones.map(item => item.id),
        layout?.dynamic?.id || 'uav_live_01',
      ].join(',')
      container.dataset.grassRepeatMeters = '2'

      let hasPose = false
      let showInitialDrone = Boolean(layout?.dynamic)
      let lastRunId = ''
      let lastYaw = layout?.dynamic?.yaw || 0
      const drone = makeDrone(THREE)
      drone.name = layout?.dynamic?.id || 'uav_live_01'
      drone.userData.droneId = drone.name
      drone.userData.dynamic = true
      if (layout?.dynamic) {
        const initial = layout.dynamic.position
        drone.position.set(initial.x, initial.y, initial.z)
        drone.rotation.y = lastYaw
      }
      scene.add(drone)
      addDroneLabel(drone, 'PX4', true)
      rotorDrones.push(drone)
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
        camera.aspect = width / height
        camera.updateProjectionMatrix()
      }
      const observer = new ResizeObserver(resize)
      observer.observe(container)
      resize()
      const clock = new THREE.Clock()
      let frame = 0
      let fpsFrames = 0
      let fpsLast = performance.now()
      const animate = () => {
        frame = requestAnimationFrame(animate)
        const delta = Math.min(0.08, clock.getDelta())
        if (qualityRef.current !== currentQuality) applyQuality(qualityRef.current)
        const current = latestRef.current
        treeGroups.forEach(group => { group.visible = layersRef.current.trees })
        routeGroup.visible = layersRef.current.route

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
        // 启动前/离线展示布局 home；新 run 尚无有效位姿时不沿用上一局位置。
        drone.visible = hasPose || showInitialDrone
        rotorDrones.forEach(item => {
          const speed = rotorSpeedFor(current.status, item.userData.dynamic === true)
          item.userData.rotors.forEach((rotor, index) => {
            rotor.rotation.y += delta * speed * (index % 2 ? -1 : 1)
            if (rotor.userData.blur) {
              rotor.userData.blur.material.opacity = speed > 5 ? 0.18 : 0.075
            }
          })
        })
        if (frame % 12 === 0) {
          const first = rotorDrones[0]?.userData.rotors?.[0]
          if (first) container.dataset.rotorAngle = first.rotation.y.toFixed(4)
        }
        if (followRef.current && hasPose) {
          const shift = drone.position.clone().add(new THREE.Vector3(0, 1.2, 0)).sub(controls.target)
          controls.target.add(shift)
          camera.position.add(shift)
        }
        controls.update()
        if (frame % 2 === 0) {
          const width = container.clientWidth || 800
          const height = container.clientHeight || 480
          const occupied = []
          let visibleLabels = 0
          droneLabels.forEach(({ object, element }) => {
            object.getWorldPosition(labelProjection)
            labelProjection.y += 1.05
            labelProjection.project(camera)
            if (!object.visible || labelProjection.z > 1
              || Math.abs(labelProjection.x) > 1.08 || Math.abs(labelProjection.y) > 1.08) {
              element.style.display = 'none'
              return
            }
            const baseX = (labelProjection.x * 0.5 + 0.5) * width
            const baseY = (-labelProjection.y * 0.5 + 0.5) * height
            const candidates = [
              [baseX, baseY - 31], [baseX, baseY - 54],
              [baseX + 34, baseY - 20], [baseX - 34, baseY - 20],
            ]
            let placed = null
            for (const [x, y] of candidates) {
              const rect = { x: x - 21, y: y - 11, w: 42, h: 22 }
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
        if (mode === 'top') {
          camera.position.set(0.01, 105, 0.01)
          controls.target.set(0, 0, 0)
        } else if (mode === 'route') {
          camera.position.set(73, 64, 76)
          controls.target.set(3, 4, 3)
        } else if (mode === 'close') {
          camera.position.copy(closeTarget).add(closePosition)
          controls.target.copy(closeTarget)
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
    setView(mode)
    runtimeRef.current?.setView(mode)
  }
  const toggleFollow = () => {
    const next = !follow
    setFollow(next)
    followRef.current = next
    if (next) {
      setView('follow')
      runtimeRef.current?.setView('home')
    }
  }

  return <div className="live-orchard-scene" data-testid="live-orchard-scene" data-stale={stale ? 'true' : 'false'}>
    <div className="scene-canvas" ref={mountRef} />
    {loading && <div className="scene-loading"><LoaderCircle size={20} className="spin" />正在加载地形与 4,921 株实例化芒果树…</div>}
    {error && <div className="scene-error">场景加载失败：{error}</div>}
    <div className="scene-top-left">
      <span className="scene-label"><i className={stale ? 'stale' : ''} />SITE_03 · 4,921 株 · 7 展示 + 1 架 PX4</span>
      <small>合成果园，非真实测绘；网页为遥测驱动轻量三维，不是 Gazebo 视频</small>
    </div>
    <div className="live-scene-state" data-testid="live-scene-flight-state">
      <span>STATE</span><strong>{status?.mission_state || 'OFFLINE'}</strong>
      <small>{status?.run_id || '等待 SITL 状态'}</small>
    </div>
    <div className="scene-tools">
      <button title="放大" onClick={() => runtimeRef.current?.zoom(0.84)}><Plus size={17} /></button>
      <button title="缩小" onClick={() => runtimeRef.current?.zoom(1.19)}><Minus size={17} /></button>
      <button title="home 视角" className={view === 'home' ? 'active' : ''} onClick={() => changeView('home')}><RotateCcw size={16} /></button>
      <button title="机群近景" className={view === 'close' ? 'active' : ''} onClick={() => changeView('close')}><Focus size={16} /></button>
      <button title="全航线视角" className={view === 'route' ? 'active' : ''} onClick={() => changeView('route')}><RouteIcon size={16} /></button>
      <button title="俯视" className={view === 'top' ? 'active' : ''} onClick={() => changeView('top')}><Box size={16} /></button>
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
      <span><i className="legend-drone" />x500_live + 展示机</span>
      <span><i className="legend-route" />7 点演示航线</span>
      <label><input type="checkbox" checked={layers.trees} onChange={e => setLayers(v => ({ ...v, trees: e.target.checked }))} />树冠</label>
      <label><input type="checkbox" checked={layers.route} onChange={e => setLayers(v => ({ ...v, route: e.target.checked }))} />航线</label>
    </div>
    <div className="scene-scale"><span>{treeCount ? `${treeCount.toLocaleString()} 株已实例化` : '正在读取树位'}</span><small>home 为原点 · ENU → Three Y-up{fps ? ` · ${fps} FPS` : ''}</small></div>
    <div className="scene-compass" aria-hidden="true"><span>N</span><i /></div>
  </div>
}
