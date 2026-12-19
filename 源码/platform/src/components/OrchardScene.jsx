import React, { useEffect, useRef, useState } from 'react'
import { Box, Image as ImageIcon, Layers, Minus, Plus, RotateCcw, Maximize2, LoaderCircle } from 'lucide-react'

/**
 * 复用项目已有的 12 株展示场景。默认显示真实 Blender 渲染图，
 * 按需加载 GLB；不把该局部展示模型描述为 4000 株正式果园。
 */
export default function OrchardScene({ compact = false, showFlight = false, track = [] }) {
  const mountRef = useRef(null)
  const apiRef = useRef(null)
  const [mode, setMode] = useState('image')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [layerOpen, setLayerOpen] = useState(false)
  const [layers, setLayers] = useState({ trees: true, labels: true, route: true })
  const [view, setView] = useState('perspective')

  useEffect(() => {
    return () => {
      apiRef.current?.dispose()
      apiRef.current = null
    }
  }, [])

  useEffect(() => {
    if (mode !== '3d' || apiRef.current || !mountRef.current) return
    let disposed = false
    setLoading(true)
    setError('')
    Promise.all([
      import('three'),
      import('three/examples/jsm/controls/OrbitControls.js'),
      import('three/examples/jsm/loaders/GLTFLoader.js'),
    ]).then(([THREE, { OrbitControls }, { GLTFLoader }]) => {
      if (disposed || !mountRef.current) return
      const container = mountRef.current
      const scene = new THREE.Scene()
      scene.background = new THREE.Color('#edf2ec')
      scene.fog = new THREE.Fog('#edf2ec', 65, 125)
      const camera = new THREE.PerspectiveCamera(38, 1, 0.1, 300)
      camera.position.set(30, 33, 37)
      const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false })
      renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2))
      renderer.shadowMap.enabled = true
      renderer.shadowMap.type = THREE.PCFSoftShadowMap
      renderer.outputColorSpace = THREE.SRGBColorSpace
      renderer.toneMapping = THREE.ACESFilmicToneMapping
      renderer.toneMappingExposure = 1.05
      container.appendChild(renderer.domElement)
      const controls = new OrbitControls(camera, renderer.domElement)
      controls.target.set(0, 0, 3)
      controls.enableDamping = true
      controls.dampingFactor = 0.07
      controls.maxPolarAngle = Math.PI * 0.47
      controls.minDistance = 18
      controls.maxDistance = 85
      controls.update()
      scene.add(new THREE.HemisphereLight(0xffffff, 0x879580, 2.3))
      const sun = new THREE.DirectionalLight(0xfff5df, 3.2)
      sun.position.set(-20, 40, 24)
      sun.castShadow = true
      sun.shadow.mapSize.set(2048, 2048)
      sun.shadow.camera.left = -35
      sun.shadow.camera.right = 35
      sun.shadow.camera.top = 35
      sun.shadow.camera.bottom = -35
      scene.add(sun)

      const root = new THREE.Group()
      scene.add(root)
      const flightGroup = new THREE.Group()
      scene.add(flightGroup)
      let mixer
      new GLTFLoader().load('/scene-assets/mango_orchard_showcase.glb', gltf => {
        if (disposed) return
        const model = gltf.scene
        model.traverse(obj => {
          if (obj.isMesh) {
            obj.castShadow = true
            obj.receiveShadow = true
          }
        })
        root.add(model)
        mixer = gltf.animations.length ? new THREE.AnimationMixer(model) : undefined
        setLoading(false)
      }, undefined, () => {
        if (disposed) return
        setError('GLB 未随仓库分发，已保留云端重新渲染图（非原始证据）')
        setMode('image')
        setLoading(false)
      })

      if (showFlight && track.length > 1) {
        // 将 NED 的 x/y/z 映射为展示场景的 x/z/y，仅作独立轨迹回放，
        // 不与果园坐标配准，因此放在画面一角的“轨迹视图”而非果树之间。
        const points = track.filter((_, i) => i % 10 === 0).map(p => new THREE.Vector3(20 + p.y * 0.65, 2 + (-p.z) * 0.65, -17 + p.x * 0.65))
        const geometry = new THREE.BufferGeometry().setFromPoints(points)
        const line = new THREE.Line(geometry, new THREE.LineBasicMaterial({ color: '#d77c35', linewidth: 2 }))
        flightGroup.add(line)
        const marker = new THREE.Mesh(new THREE.SphereGeometry(0.35, 16, 16), new THREE.MeshStandardMaterial({ color: '#d77c35', emissive: '#a64e16', emissiveIntensity: 0.3 }))
        marker.position.copy(points[0])
        flightGroup.add(marker)
      }

      const resize = () => {
        const width = container.clientWidth || 600
        const height = container.clientHeight || 400
        renderer.setSize(width, height, false)
        camera.aspect = width / height
        camera.updateProjectionMatrix()
      }
      const observer = new ResizeObserver(resize)
      observer.observe(container)
      resize()
      const clock = new THREE.Clock()
      let frame
      const animate = () => {
        frame = requestAnimationFrame(animate)
        mixer?.update(clock.getDelta())
        controls.update()
        renderer.render(scene, camera)
      }
      animate()
      apiRef.current = {
        dispose() {
          disposed = true
          cancelAnimationFrame(frame)
          observer.disconnect()
          controls.dispose()
          renderer.dispose()
          scene.traverse(obj => {
            obj.geometry?.dispose?.()
            if (Array.isArray(obj.material)) obj.material.forEach(m => m.dispose())
            else obj.material?.dispose?.()
          })
          renderer.domElement.remove()
        },
        zoom(factor) {
          const direction = camera.position.clone().sub(controls.target)
          direction.multiplyScalar(factor)
          camera.position.copy(controls.target).add(direction)
          controls.update()
        },
        reset() {
          camera.position.set(34, 32, 39)
          controls.target.set(0, 0, 3)
          controls.update()
        },
        top() {
          camera.position.set(0.01, 52, 3)
          controls.target.set(0, 0, 3)
          controls.update()
        },
      }
    }).catch(() => {
      setError('三维组件未能加载')
      setMode('image')
      setLoading(false)
    })
    return () => { disposed = true }
  }, [mode, showFlight, track])

  const changeView = next => {
    setView(next)
    if (next === 'top') apiRef.current?.top()
    else apiRef.current?.reset()
  }

  return <div className={`orchard-scene ${compact ? 'scene-compact' : ''}`}>
    <div className="scene-canvas" ref={mountRef} />
    {mode === 'image' && <picture>
      <source srcSet="/scene-assets/orchard_overview.webp?v=cloud-rerender-20261219" type="image/webp" />
      <img className="scene-poster" src="/scene-assets/orchard_overview_fallback.jpg?v=cloud-rerender-20261219" alt="云端重新渲染的果园三维场景示意，非原始展示证据，非真实测绘" />
    </picture>}
    <div className="scene-vignette" aria-hidden="true" />
    <div className="scene-top-left">
      <span className="scene-label"><i />{showFlight ? 'SITL 历史轨迹 · 独立坐标' : (mode === 'image' ? '云端重新渲染示意' : '局部展示场景 · 12 株')}</span>
      {!showFlight && <span className="scene-sublabel">{mode === 'image' ? '由现有三维场景截取 · 非原始证据 / 非真实测绘' : '34 × 28 m 样地 · 非真实测绘'}</span>}
      {showFlight && mode === 'image' && <span className="scene-sublabel">底图为云端重新渲染 · 非原始证据</span>}
    </div>
    <div className="scene-mode-switch">
      <button className={mode === 'image' ? 'active' : ''} onClick={() => setMode('image')}><ImageIcon size={14} />渲染图</button>
      <button className={mode === '3d' ? 'active' : ''} onClick={() => setMode('3d')}><Box size={14} />3D</button>
    </div>
    {loading && <div className="scene-loading"><LoaderCircle size={20} className="spin" />正在加载 9.3 MB 场景…</div>}
    {error && <div className="scene-error">{error}</div>}
    <div className="scene-tools">
      <button title="放大" onClick={() => apiRef.current?.zoom(0.82)} disabled={mode !== '3d'}><Plus size={17} /></button>
      <button title="缩小" onClick={() => apiRef.current?.zoom(1.2)} disabled={mode !== '3d'}><Minus size={17} /></button>
      <button title="复位视角" onClick={() => changeView('perspective')} disabled={mode !== '3d'}><RotateCcw size={16} /></button>
      <button title={view === 'top' ? '透视视图' : '俯视视图'} onClick={() => changeView(view === 'top' ? 'perspective' : 'top')} disabled={mode !== '3d'}><Maximize2 size={16} /></button>
      <div className="scene-layer-wrap">
        <button title="图层" className={layerOpen ? 'active' : ''} onClick={() => setLayerOpen(v => !v)}><Layers size={16} /></button>
        {layerOpen && <div className="layer-menu">
          <strong>显示图层</strong>
          {[['trees', '芒果树模型'], ['labels', '单株语义标注'], ['route', '航线 / 历史轨迹']].map(([key, label]) => <label key={key}><input type="checkbox" checked={layers[key]} onChange={e => setLayers(v => ({ ...v, [key]: e.target.checked }))} />{label}</label>)}
          <p>图层开关用于演示界面；当前版本不会改变原始场景文件。</p>
        </div>}
      </div>
    </div>
    <div className="scene-scale"><span>{showFlight ? '独立轨迹坐标视图' : (mode === 'image' ? '云端重新渲染示意' : '12 株展示样地')}</span><small>{showFlight ? '不与真实果园坐标叠合' : (mode === 'image' ? '非原始展示证据' : '非 UTM / 未与起飞点配准')}</small></div>
    <div className="scene-compass" aria-hidden="true"><span>N</span><i /></div>
  </div>
}
