"""
Herosaver importer for Blender.

Install: Edit > Preferences > Add-ons > (v) menu > Install from Disk... > pick this .py file, enable it.

File > Import > Herosaver (.glb) imports a GLB made with Herosaver's saveGlb() and tidies it up:
  - one collection per part of the figure, inside a collection named after the file:
    human, items, baseplate and one per creature (canine, hawk, ... named after their armatures),
  - the "<name>_TPose" / "<name>_Pose" armatures go into the collection of their creature,
  - the merged helper armature ("Armature") is removed, meshes keep their place (bind pose),
  - the tiny "<name>_placeholder" meshes are removed,
  - rigid parts (eyes, teeth, items on a hand or belt) are parented to their bone of the _TPose armature,
    so they follow it when you pose it.

The same clean-up is available for an already imported GLB: 3D View > Sidebar (N) > Herosaver.
The sidebar also poses the _TPose armatures like the on-screen pose (from the _Pose armatures) and back.

Older GLBs without Herosaver metadata are sorted by names and vertex groups instead.
"""

bl_info = {
    'name': 'Herosaver Importer',
    'author': 'Herosaver',
    'version': (1, 0, 0),
    'blender': (4, 2, 0),
    'location': 'File > Import > Herosaver (.glb), View3D > Sidebar > Herosaver',
    'description': 'Import Herosaver GLBs sorted into collections per figure part',
    'category': 'Import-Export',
}

import os
import re

import bpy
from bpy.props import BoolProperty, StringProperty
from bpy_extras.io_utils import ImportHelper
from mathutils import Matrix

ARMATURE_RE = re.compile(r'^(.+)_(TPose|Pose)$')
UNNAMED_RE = re.compile(r'^Armature_\d+$')
BASE_RE = re.compile(r'^base', re.I)
ITEM_RE = re.compile(r'item', re.I)
HUMAN = 'human'


def base_name(obj):
    """name without Blender's .001 suffix"""
    return re.sub(r'\.\d{3}$', '', obj.name)


def armature_info(obj):
    """(creature name, 'TPose'|'Pose') for a Herosaver armature, else None"""
    if obj.type != 'ARMATURE':
        return None
    m = ARMATURE_RE.match(base_name(obj))
    return (m.group(1), m.group(2)) if m else None


def armature_group(name, arm):
    """collection for an armature named <name>_TPose: the unnamed skeleton of the base item -> baseplate"""
    if UNNAMED_RE.match(name):
        if any('baseitem' in b.name.lower() for b in arm.data.bones):
            return 'baseplate'
    return name


def dominant_bone(mesh):
    """vertex group that carries (almost) all weight, if the mesh is bound to a single bone"""
    if not mesh.vertex_groups or not mesh.data.vertices:
        return None
    totals = {}
    for v in mesh.data.vertices:
        for g in v.groups:
            if g.weight > 0:
                totals[g.group] = totals.get(g.group, 0.0) + g.weight
    if len(totals) != 1:
        return None
    gi = next(iter(totals))
    return mesh.vertex_groups[gi].name


def classify(mesh, creatures, bone_owner):
    """collection name for a mesh: metadata first, then names, then its vertex groups"""
    group = mesh.get('herosaver_group')
    if group:
        return 'human' if group == 'other' and HUMAN in creatures else group
    name = base_name(mesh)
    if BASE_RE.match(name):
        return 'baseplate'
    if ITEM_RE.search(name):
        return 'items'
    for c in sorted(creatures, key=len, reverse=True):
        if c != HUMAN and name.lower().startswith(c.lower()):
            return c
    bone = dominant_bone(mesh)
    if bone and bone in bone_owner:
        return bone_owner[bone]
    return HUMAN


def get_collection(name, parent):
    for c in parent.children:
        if re.sub(r'\.\d{3}$', '', c.name) == name:
            return c
    c = bpy.data.collections.new(name)
    parent.children.link(c)
    return c


def move_to(obj, coll):
    for c in list(obj.users_collection):
        if c != coll:
            c.objects.unlink(obj)
    if coll not in obj.users_collection:
        coll.objects.link(obj)


def parent_to_bone(obj, arm, bone_name):
    """bone-parent obj without moving it"""
    world = obj.matrix_world.copy()
    pb = arm.pose.bones[bone_name]
    obj.parent = arm
    obj.parent_type = 'BONE'
    obj.parent_bone = bone_name
    parent_world = arm.matrix_world @ pb.matrix @ Matrix.Translation((0, pb.bone.length, 0))
    obj.matrix_parent_inverse = parent_world.inverted()
    obj.matrix_basis = world


def depth(bone):
    d = 0
    while bone.parent:
        d += 1
        bone = bone.parent
    return d


def pose_like(arm, ref):
    """pose `arm` so every bone matches the rest pose of the same-named bone of `ref`"""
    ref_bones = ref.data.bones
    for pb in sorted(arm.pose.bones, key=lambda b: depth(b.bone)):
        rb = ref_bones.get(pb.name)
        if rb is not None:
            pb.matrix = arm.matrix_world.inverted() @ ref.matrix_world @ rb.matrix_local
            bpy.context.view_layer.update()


def organize(context, objects, title, remove_rig=True, remove_placeholders=True, attach_rigid=True):
    objects = [o for o in objects if o.name in bpy.data.objects]
    # bone display shapes the glTF importer creates
    shapes = {pb.custom_shape for o in objects if o.type == 'ARMATURE' for pb in o.pose.bones if pb.custom_shape}

    arms = {}  # creature -> {'TPose': obj, 'Pose': obj}
    merged = []
    for o in objects:
        if o.type != 'ARMATURE':
            continue
        info = armature_info(o)
        if info:
            arms.setdefault(info[0], {})[info[1]] = o
        else:
            merged.append(o)

    # which collection each armature (and bone name) belongs to
    arm_group = {}
    for name, variants in arms.items():
        any_arm = variants.get('TPose') or variants.get('Pose')
        arm_group[name] = armature_group(name, any_arm)
    creatures = {g for g in arm_group.values() if g not in ('baseplate',)}
    bone_owner = {}
    for name in sorted(arms, key=lambda n: n != HUMAN):  # human first, then the creatures
        tpose = arms[name].get('TPose') or arms[name].get('Pose')
        for b in tpose.data.bones:
            bone_owner.setdefault(b.name, arm_group[name])

    meshes = [o for o in objects if o.type == 'MESH' and o not in shapes]
    placeholders = [o for o in meshes if base_name(o).endswith('_placeholder')]
    meshes = [o for o in meshes if o not in placeholders]

    # classify before the merged armature (and its vertex groups) is gone
    groups = {m: classify(m, creatures, bone_owner) for m in meshes}
    rigid_bones = {}
    for m in meshes:
        chain = m.get('herosaver_bone')
        if chain:
            rigid_bones[m] = [n for n in str(chain).split('|') if n]
        elif m.parent in merged and 'herosaver_group' not in m:
            b = dominant_bone(m)
            # old export: only trust the bone if it belongs to the part's own creature (or it's an item)
            if b and (bone_owner.get(b) == groups[m] or groups[m] == 'items'):
                rigid_bones[m] = [b]

    if remove_rig:
        for arm in merged:
            for m in [c for c in objects if c.parent == arm]:
                world = m.matrix_world.copy()
                for mod in [x for x in getattr(m, 'modifiers', []) if x.type == 'ARMATURE' and x.object == arm]:
                    m.modifiers.remove(mod)
                if m.type == 'MESH':
                    m.vertex_groups.clear()
                m.parent = None
                m.matrix_world = world
            data = arm.data
            bpy.data.objects.remove(arm, do_unlink=True)
            if data.users == 0:
                bpy.data.armatures.remove(data)

    if remove_placeholders:
        for p in placeholders:
            data = p.data
            bpy.data.objects.remove(p, do_unlink=True)
            if data and data.users == 0:
                bpy.data.meshes.remove(data)

    root = get_collection(title, context.scene.collection)
    for name, variants in arms.items():
        coll = get_collection(arm_group[name], root)
        for o in variants.values():
            move_to(o, coll)
            if not remove_placeholders:
                for c in o.children:
                    move_to(c, coll)
    for m in meshes:
        move_to(m, get_collection(groups[m], root))
    for arm in ([] if remove_rig else merged):
        move_to(arm, get_collection('rig', root))

    attached = 0
    if attach_rigid:
        tposes = [arms[n]['TPose'] for n in sorted(arms, key=lambda n: n != HUMAN) if 'TPose' in arms[n]]
        for m, chain in rigid_bones.items():
            if m.parent is not None:
                continue
            own = [a for a in tposes if arm_group[armature_info(a)[0]] == groups[m]]
            for bone in chain:
                arm = next((a for a in own + tposes if bone in a.data.bones), None)
                if arm:
                    parent_to_bone(m, arm, bone)
                    attached += 1
                    break

    counts = {}
    for g in groups.values():
        counts[g] = counts.get(g, 0) + 1
    return counts, attached, len(merged) if remove_rig else 0


class HEROSAVER_OT_import(bpy.types.Operator, ImportHelper):
    """Import a Herosaver GLB and sort it into collections"""
    bl_idname = 'import_scene.herosaver_glb'
    bl_label = 'Import Herosaver GLB'
    bl_options = {'REGISTER', 'UNDO'}

    filename_ext = '.glb'
    filter_glob: StringProperty(default='*.glb;*.gltf', options={'HIDDEN'})
    remove_rig: BoolProperty(name='Remove merged armature', default=True,
                             description='Delete the helper armature "Armature" the meshes are parented to')
    remove_placeholders: BoolProperty(name='Remove placeholders', default=True,
                                      description='Delete the tiny "<name>_placeholder" meshes of the armatures')
    attach_rigid: BoolProperty(name='Attach rigid parts to bones', default=True,
                               description='Parent eyes, teeth and items to their bone of the _TPose armature')

    def execute(self, context):
        before = set(bpy.data.objects)
        result = bpy.ops.import_scene.gltf(filepath=self.filepath)
        if 'FINISHED' not in result:
            return result
        new = [o for o in bpy.data.objects if o not in before]
        title = os.path.splitext(os.path.basename(self.filepath))[0]
        counts, attached, removed = organize(context, new, title, self.remove_rig, self.remove_placeholders, self.attach_rigid)
        self.report({'INFO'}, f'Herosaver: {sum(counts.values())} meshes in {len(counts)} collections, '
                              f'{attached} rigid parts attached, {removed} merged armature(s) removed')
        return {'FINISHED'}


class HEROSAVER_OT_organize(bpy.types.Operator):
    """Sort an already imported Herosaver GLB (selected objects, or all if none are selected) into collections"""
    bl_idname = 'herosaver.organize'
    bl_label = 'Sort into Collections'
    bl_options = {'REGISTER', 'UNDO'}

    remove_rig: BoolProperty(name='Remove merged armature', default=True)
    remove_placeholders: BoolProperty(name='Remove placeholders', default=True)
    attach_rigid: BoolProperty(name='Attach rigid parts to bones', default=True)
    title: StringProperty(name='Collection', default='Herosaver')

    def execute(self, context):
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        objs = list(context.selected_objects) or list(context.scene.objects)
        # include the children of selected armatures
        for o in list(objs):
            objs.extend(c for c in o.children_recursive if c not in objs)
        counts, attached, removed = organize(context, objs, self.title, self.remove_rig, self.remove_placeholders, self.attach_rigid)
        self.report({'INFO'}, f'Herosaver: {sum(counts.values())} meshes in {len(counts)} collections, '
                              f'{attached} rigid parts attached, {removed} merged armature(s) removed')
        return {'FINISHED'}


def tpose_pairs(context):
    found = {}
    for o in context.scene.objects:
        info = armature_info(o)
        if info:
            found.setdefault(info[0], {})[info[1]] = o
    return [(v['TPose'], v['Pose']) for v in found.values() if 'TPose' in v and 'Pose' in v]


class HEROSAVER_OT_pose(bpy.types.Operator):
    """Pose every _TPose armature like its _Pose armature (the on-screen pose)"""
    bl_idname = 'herosaver.pose'
    bl_label = 'On-screen Pose'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        pairs = tpose_pairs(context)
        for tpose, pose in pairs:
            pose_like(tpose, pose)
        self.report({'INFO'}, f'Herosaver: posed {len(pairs)} armature(s)')
        return {'FINISHED'}


class HEROSAVER_OT_rest(bpy.types.Operator):
    """Put every _TPose armature back into its rest pose (T-pose)"""
    bl_idname = 'herosaver.rest'
    bl_label = 'T-Pose'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        for tpose, _ in tpose_pairs(context):
            for pb in tpose.pose.bones:
                pb.matrix_basis = Matrix.Identity(4)
        context.view_layer.update()
        return {'FINISHED'}


class HEROSAVER_PT_panel(bpy.types.Panel):
    bl_label = 'Herosaver'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Herosaver'

    def draw(self, context):
        col = self.layout.column(align=True)
        col.operator(HEROSAVER_OT_import.bl_idname, icon='IMPORT')
        col.operator(HEROSAVER_OT_organize.bl_idname, icon='OUTLINER_COLLECTION')
        col.separator()
        col.label(text='_TPose armatures:')
        row = col.row(align=True)
        row.operator(HEROSAVER_OT_pose.bl_idname, icon='ARMATURE_DATA')
        row.operator(HEROSAVER_OT_rest.bl_idname, icon='LOOP_BACK')


def menu_import(self, context):
    self.layout.operator(HEROSAVER_OT_import.bl_idname, text='Herosaver (.glb)')


classes = (HEROSAVER_OT_import, HEROSAVER_OT_organize, HEROSAVER_OT_pose, HEROSAVER_OT_rest, HEROSAVER_PT_panel)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.TOPBAR_MT_file_import.append(menu_import)


def unregister():
    bpy.types.TOPBAR_MT_file_import.remove(menu_import)
    for c in reversed(classes):
        bpy.utils.unregister_class(c)


if __name__ == '__main__':
    register()
