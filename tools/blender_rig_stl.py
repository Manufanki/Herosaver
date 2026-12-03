"""
Rig meshes with an armature exported by Herosaver.

Two cases (CONFIG['mesh_pose']):
  'tpose' - meshes from saveGlb() whose weights could not be exported: they already sit in the bind
            pose, exactly on "<name>_TPose". Select them and run: they get automatic weights on
            the _TPose armature and (optionally) are posed like "<name>_Pose". No manual alignment.
  'pose'  - your own posed mesh (e.g. an STL), aligned by hand onto "<name>_Pose" (see below).

Workflow in Blender (Scripting tab, open this file, adjust CONFIG, run):

  1. Import your STL and the Herosaver GLB (saveArmature() or saveGlb()).
     You get "<name>_Pose" (on-screen pose) and "<name>_TPose" (bind pose) armatures.
  2. Align once: move/rotate/scale the STL mesh so it sits exactly on the "<name>_Pose" armature
     (do NOT transform the armatures themselves).
  3. Select the STL mesh object(s), set CONFIG, run the script.

The script
  - binds the selected meshes to the _Pose armature with automatic weights (deform bones only),
  - optionally poses the rig into the T-pose taken from the _TPose armature,
  - optionally makes that T-pose the new rest pose (mesh + armature), ready for animation.

Only the armature data and your own mesh are used.
"""

import re
import bpy

CONFIG = {
    # 'tpose': selected meshes are in bind pose (saveGlb parts); 'pose': selected meshes are posed
    'mesh_pose': 'tpose',
    # in 'tpose' mode: afterwards pose the rig like the on-screen pose
    'to_pose': True,
    # armature names as imported (Blender may append .001 etc.)
    'pose_armature': 'human_Pose',
    'tpose_armature': 'human_TPose',
    # bones used for automatic weights: regex on the bone name (others get use_deform = False)
    # (Herosaver exports only deform bones by default, so all of them are used)
    'deform_bones': r'.*',
    # bones to skip even if they match
    'skip_bones': r'',
    # merge duplicate STL vertices first (STL stores every triangle separately)
    'merge_distance': 0.0001,
    # after binding: pose the rig into the T-pose
    'to_tpose': True,
    # ... and make the T-pose the new rest pose of mesh + armature
    'apply_tpose_as_rest': True,
    # delete the tiny "<name>_placeholder" meshes Herosaver adds
    'remove_placeholders': True,
}


def find_object(name):
    obj = bpy.data.objects.get(name)
    if obj is None:
        # allow "name.001" etc.
        for o in bpy.data.objects:
            if o.name.split('.')[0] == name:
                return o
        raise RuntimeError(f'Object "{name}" not found')
    return obj


def set_deform_bones(arm, cfg):
    use = re.compile(cfg['deform_bones'])
    skip = re.compile(cfg['skip_bones']) if cfg['skip_bones'] else None
    count = 0
    for b in arm.data.bones:
        if 'deform' in b.keys():
            # flag written by Herosaver: connecting joints are kept for the hierarchy but don't deform
            deform = bool(b['deform'])
        else:
            deform = bool(use.search(b.name)) and not (skip and skip.search(b.name))
        b.use_deform = deform
        count += deform
    print(f'[herosaver] {count} deform bones of {len(arm.data.bones)}')


def prepare_meshes(meshes, cfg):
    for m in meshes:
        bpy.ops.object.select_all(action='DESELECT')
        m.select_set(True)
        bpy.context.view_layer.objects.active = m
        bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
        if cfg['merge_distance']:
            bpy.ops.object.mode_set(mode='EDIT')
            bpy.ops.mesh.select_all(action='SELECT')
            bpy.ops.mesh.remove_doubles(threshold=cfg['merge_distance'])
            bpy.ops.object.mode_set(mode='OBJECT')


def bind(meshes, arm):
    bpy.ops.object.select_all(action='DESELECT')
    for m in meshes:
        m.select_set(True)
    arm.select_set(True)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.parent_set(type='ARMATURE_AUTO')


def depth(bone):
    d = 0
    while bone.parent:
        d += 1
        bone = bone.parent
    return d


def pose_like(arm, ref):
    """Pose `arm` so every bone matches the rest pose of the same-named bone in `ref` (armature space)."""
    ref_bones = ref.data.bones
    by_depth = {}
    for pb in arm.pose.bones:
        by_depth.setdefault(depth(pb.bone), []).append(pb)
    for d in sorted(by_depth):
        for pb in by_depth[d]:
            rb = ref_bones.get(pb.name)
            if rb is not None:
                pb.matrix = rb.matrix_local.copy()
        bpy.context.view_layer.update()


def apply_pose_as_rest(arm, meshes):
    for m in meshes:
        mod = next((x for x in m.modifiers if x.type == 'ARMATURE' and x.object == arm), None)
        if mod is None:
            continue
        bpy.context.view_layer.objects.active = m
        name = mod.name
        bpy.ops.object.modifier_apply(modifier=name)
        new = m.modifiers.new(name, 'ARMATURE')
        new.object = arm
    bpy.ops.object.select_all(action='DESELECT')
    arm.select_set(True)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode='POSE')
    bpy.ops.pose.armature_apply(selected=False)
    bpy.ops.object.mode_set(mode='OBJECT')


def run(cfg=CONFIG, meshes=None):
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    meshes = meshes or [o for o in bpy.context.selected_objects if o.type == 'MESH']
    if not meshes:
        raise RuntimeError('Select your mesh object(s) first')

    if cfg.get('mesh_pose', 'pose') == 'tpose':
        arm = find_object(cfg['tpose_armature'])
        set_deform_bones(arm, cfg)
        prepare_meshes(meshes, dict(cfg, merge_distance=0))
        bind(meshes, arm)
        print('[herosaver] bound', [m.name for m in meshes], 'to', arm.name)
        if cfg.get('to_pose'):
            pose_like(arm, find_object(cfg['pose_armature']))
            print('[herosaver] posed like', cfg['pose_armature'])
        return

    arm = find_object(cfg['pose_armature'])
    tpose = find_object(cfg['tpose_armature']) if cfg['to_tpose'] else None

    if cfg['remove_placeholders']:
        for o in [o for o in bpy.data.objects if o.type == 'MESH' and o.name.split('.')[0].endswith('_placeholder')]:
            if o not in meshes:
                bpy.data.objects.remove(o, do_unlink=True)

    set_deform_bones(arm, cfg)
    prepare_meshes(meshes, cfg)
    bind(meshes, arm)
    print('[herosaver] bound', [m.name for m in meshes], 'to', arm.name)

    if tpose is not None:
        pose_like(arm, tpose)
        print('[herosaver] posed into T-pose from', tpose.name)
        if cfg['apply_tpose_as_rest']:
            apply_pose_as_rest(arm, meshes)
            print('[herosaver] T-pose applied as rest pose')


if __name__ == '__main__':
    run()
