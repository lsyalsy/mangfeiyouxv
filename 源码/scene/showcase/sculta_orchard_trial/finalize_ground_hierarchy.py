import bpy
from mathutils import Vector

scene = bpy.context.scene


def bounds(parts):
    bpy.context.view_layer.update()
    deps = bpy.context.evaluated_depsgraph_get()
    points = []
    for obj in parts:
        if obj.type != 'MESH':
            continue
        ev = obj.evaluated_get(deps)
        mesh = ev.to_mesh()
        points.extend(ev.matrix_world @ v.co for v in mesh.vertices)
        ev.to_mesh_clear()
    return (Vector(tuple(min(p[i] for p in points) for i in range(3))),
            Vector(tuple(max(p[i] for p in points) for i in range(3))))


def make_root(name, parts):
    low, high = bounds(parts)
    root = bpy.data.objects.get(name)
    if root and root.type != 'EMPTY':
        root = None
    if root is None:
        root = bpy.data.objects.new(name, None)
        scene.collection.objects.link(root)
    root.location = ((low.x + high.x) / 2, (low.y + high.y) / 2, low.z)
    root.empty_display_type = 'PLAIN_AXES'
    root.empty_display_size = 0.18
    bpy.context.view_layer.update()
    for obj in parts:
        world = obj.matrix_world.copy()
        obj.parent = root
        obj.matrix_world = world
    root['display_height_m'] = high.z - low.z
    root['layout_note'] = '用户确认的缩小比例；位置为示意，不是实测株行距'
    return root


for i in range(1, 6):
    group = f'tree_{i:02d}'
    parts = [o for o in scene.objects if o.get('layout_group') == group and o.type == 'MESH']
    if parts:
        make_root(group, parts)

parts = [o for o in scene.objects if o.get('layout_group') == 'drone' and o.type == 'MESH']
if parts:
    make_root('drone', parts)

pad = bpy.data.objects['pad']
bpy.ops.object.select_all(action='DESELECT')
pad.select_set(True)
bpy.context.view_layer.objects.active = pad
scene.cursor.location = (0, 0, 0)
bpy.ops.object.origin_set(type='ORIGIN_CURSOR', center='MEDIAN')
pad['origin_note'] = '世界原点(0,0,0)位于停机坪底部中心'

scene.camera = bpy.data.objects['ground_orchard_camera']
scene.render.resolution_x = 1200
scene.render.resolution_y = 900
for screen in bpy.data.screens:
    for area in screen.areas:
        if area.type == 'VIEW_3D':
            sp = area.spaces.active
            sp.region_3d.view_perspective = 'CAMERA'
            sp.shading.type = 'MATERIAL'
            sp.clip_start = 0.02
            sp.clip_end = 2000
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(filepath=bpy.data.filepath)
print('HIERARCHY_AND_ORIGIN_OK')
