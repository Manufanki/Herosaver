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

3D View > Sidebar (N) > Herosaver: "One Click Solution" imports a GLB and runs all seven steps, then deletes
everything the import created except the merged mesh ("Subdivision" next to it: Subdivision Surface level of
every mesh before the merge). Or run the steps one by one:
  1. Import          - plain glTF import
  2. Clean           - merge vertices by distance, then triangles to quads (every mesh)
  3. Sort            - collections, merged armature and placeholders removed, _TPose bones pointed along
                       their chain (the glTF importer leaves e.g. leg bones pointing sideways),
                       rigid parts on their bones
  4. Sort Bones      - sorts the bones into bone collections (Core, Ears, Teeth, Skirt, Fat, Muscle, Curves,
                       Shape, Twist, Face, Helmet, ...); the panel's checkboxes show/hide them, unchecked ones
                       don't deform (nothing is deleted; herosaver.remove_bones still deletes by name)
  5. Bind            - every _TPose armature gets the meshes of its collection with automatic weights;
                       weight leaking across the body (left bones on the right half) is removed,
                       items follow one bone rigidly (a held weapon: the hand's attach bone)
                       (the 'items' collection goes to the human). Ear bones only deform ear meshes
                       (left/right matched), teeth bones only deform teeth meshes, wing bones only
                       wing meshes (left/right matched), tail bones only tail meshes, saddle bones only
                       the saddle; those meshes are weighted to those bones only.
  6. On-screen Pose  - poses every _TPose armature like its _Pose armature, in pose mode only (keyed);
                       the rest pose stays the T-pose. "Rest / Pose" switches between them
  7. Merge           - copies every visible mesh as it looks now (armature applied) into a new collection
                       "Herosaver_Merged" and unites the copies into one manifold mesh (Boolean union,
                       Manifold solver); the originals stay as they are

Older GLBs without Herosaver metadata are sorted by names and vertex groups instead.
"""

bl_info = {
    'name': 'Herosaver Importer',
    'author': 'Herosaver',
    'version': (1, 11, 0),
    'blender': (4, 2, 0),
    'location': 'File > Import > Herosaver (.glb), View3D > Sidebar > Herosaver',
    'description': 'Import Herosaver GLBs sorted into collections per figure part',
    'category': 'Import-Export',
}

import os
import re

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from bpy_extras.io_utils import ImportHelper
from mathutils import Matrix

ARMATURE_RE = re.compile(r'^(.+)_(TPose|Pose)$')
UNNAMED_RE = re.compile(r'^Armature_\d+$')
BASE_RE = re.compile(r'^base', re.I)
NO_SUBDIV_RE = re.compile(r'^baseRim', re.I)  # the base rim keeps its hard edges: no Subdivision before the merge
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


def original_rest(bone):
    """rest matrix of a bone as imported (before reorient_bones), in armature space"""
    flat = bone.get('herosaver_rest')
    if flat is None:
        return bone.matrix_local.copy()
    return Matrix([list(flat[i * 4:i * 4 + 4]) for i in range(4)])


def bone_scale(bone):
    """scale Herosaver removed from a bone's rest (herosaver_scale), e.g. -1 on one axis for a mirrored
    companion: Heroforge mirrors a hawk or pet onto the other side with a negative scale"""
    sc = bone.get('herosaver_scale')
    if sc is None or len(sc) != 3 or any(abs(v) < 1e-6 for v in sc):
        return Matrix.Identity(4)
    return Matrix.Diagonal((sc[0], sc[1], sc[2], 1.0))


def pose_like(arm, ref):
    """pose `arm` so every bone matches the rest pose of the same-named bone of `ref`, including the scale
    Herosaver stored for it (a mirrored companion stays mirrored)
    (bones that reorient_bones turned keep that same turn relative to the imported bone)"""
    ref_bones = ref.data.bones
    for pb in sorted(arm.pose.bones, key=lambda b: depth(b.bone)):
        rb = ref_bones.get(pb.name)
        if rb is not None:
            turn = original_rest(pb.bone).inverted() @ pb.bone.matrix_local
            scale = bone_scale(rb) @ bone_scale(pb.bone).inverted()
            pb.matrix = arm.matrix_world.inverted() @ ref.matrix_world @ original_rest(rb) @ scale @ turn
            bpy.context.view_layer.update()


def reorient_bones(context, arm, force=False):
    """Point every bone of `arm` along its chain (towards its child) instead of the glTF node axis,
    which Blender's importer keeps and which leaves e.g. leg bones pointing sideways.
    Heads stay where they are. Bones parented objects keep their place. Runs once per armature."""
    if arm.get('herosaver_oriented') and not force:
        return 0
    from mathutils import Vector
    eps = 1e-5
    bones = arm.data.bones
    original = {b.name: original_rest(b) for b in bones}  # as imported, also on a second run
    lengths = {b.name: b.length for b in bones}
    heads = {b.name: b.head_local.copy() for b in bones}
    kids = {b.name: [c.name for c in b.children] for b in bones}
    count = {}

    def descendants(n):
        if n not in count:
            count[n] = sum(1 + descendants(c) for c in kids[n])
        return count[n]

    def target(n, head, parent_dir):
        """point the bone `n` (with this head) should aim at, or None for a leaf"""
        points = []
        for c in kids[n]:
            if NO_DIRECTION.search(c):
                continue  # attach points, belt snaps, eyes and teeth sit anywhere, they don't define a direction
            p = heads[c] if (heads[c] - head).length > eps else target(c, head, parent_dir)
            if p is not None:
                points.append((descendants(c), p))
        if not points:
            return None
        if len(points) == 1:
            return points[0][1]
        points.sort(key=lambda x: -x[0])
        if points[0][0] >= 2 * max(points[1][0], 1):
            return points[0][1]  # e.g. COG: the spine carries the rest of the body, the hips don't
        if parent_dir is not None:
            # the child that continues the chain (hand -> middle finger, head -> top of the head)
            best = max(points, key=lambda x: (x[1] - head).normalized().dot(parent_dir))
            if (best[1] - head).normalized().dot(parent_dir) > 0.7:
                return best[1]
        return sum((p for _, p in points), Vector()) / len(points)

    targets, dirs = {}, {}
    for b in sorted(bones, key=depth):
        pd = dirs.get(b.parent.name) if b.parent else None
        t = target(b.name, heads[b.name], pd)
        targets[b.name] = t
        if t is not None and (t - heads[b.name]).length > eps:
            dirs[b.name] = (t - heads[b.name]).normalized()
        else:
            dirs[b.name] = pd

    # objects hanging on bones keep their world placement
    children = [(o, o.parent_bone, o.matrix_world.copy()) for o in arm.children if o.parent_type == 'BONE']

    hidden = arm.hide_get() or arm.hide_viewport
    arm.hide_set(False)
    arm.hide_viewport = False
    for pb in arm.pose.bones:
        pb.matrix_basis = Matrix.Identity(4)
    bpy.ops.object.select_all(action='DESELECT')
    arm.select_set(True)
    context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode='EDIT')
    eb = arm.data.edit_bones
    changed = 0
    for b in sorted(eb, key=lambda b: depth(b)):
        n = b.name
        head = heads[n]
        t = targets[n]
        if t is not None and (t - head).length > eps:
            d = t - head
        elif JAW_RE.search(n) and b.parent is not None:
            # no child to aim at: the jaw points forward and down (Heroforge figures face -Y)
            d = Vector((0, -1, -1)).normalized() * max(0.5 * b.parent.length, lengths[n])
        elif b.parent is not None:
            d = (b.parent.tail - b.parent.head).normalized() * max(lengths[n], 0.5 * b.parent.length)
        else:
            continue
        b.use_connect = False
        b.head = head
        b.tail = head + d
        # roll: keep the imported axis that is most perpendicular to the new direction as Z
        axes = [original[n].col[i].to_3d().normalized() for i in range(3)]
        dn = d.normalized()
        b.align_roll(min(axes, key=lambda a: abs(a.dot(dn))))
        changed += 1
    bpy.ops.object.mode_set(mode='OBJECT')
    for b in arm.data.bones:
        b['herosaver_rest'] = [x for row in original[b.name] for x in row]
    arm['herosaver_oriented'] = True
    context.view_layer.update()
    for o, bone, world in children:
        if bone in arm.data.bones:
            o.matrix_world = world
            parent_to_bone(o, arm, bone)
    if hidden:
        arm.hide_set(True)
    return changed


def organize(context, objects, title, remove_rig=True, remove_placeholders=True, attach_rigid=True, fix_bones=True):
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

    if fix_bones:
        for variants in arms.values():
            if 'TPose' in variants:
                reorient_bones(context, variants['TPose'])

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


EAR_BONE_RE = re.compile(r'(?:^|_)ear[LR]?_|Ear')
TEETH_RE = re.compile(r'teeth|tooth', re.I)
WING_RE = re.compile(r'wing', re.I)
TAIL_RE = re.compile(r'(?:^|_)tail|Tail')
SADDLE_RE = re.compile(r'saddle', re.I)
SIDE_RE = re.compile(r'(?:[eE]ar(?:Lower|Upper)?|[wW]ing)([LR])')


def special_kind(name):
    """'ear' / 'teeth' / 'wing' / 'tail' / 'saddle' for those bones or meshes, else None: such bones only
    deform meshes of the same kind, and such meshes are only weighted to those bones"""
    if TEETH_RE.search(name):
        return 'teeth'
    if EAR_BONE_RE.search(name):
        return 'ear'
    if WING_RE.search(name):
        return 'wing'
    if TAIL_RE.search(name):
        return 'tail'
    if SADDLE_RE.search(name):
        return 'saddle'
    return None


def side_of(name):
    m = SIDE_RE.search(name)
    return m.group(1) if m else None


def jaw_of(name, is_bone):
    """'upper' / 'lower' row of a teeth mesh (teethHumanUpperMiddle) or bone (teeth_TOP_L1, teethB_snap)"""
    if is_bone:
        if re.search(r'TOP|teethT', name):
            return 'upper'
        if re.search(r'BOT|teethB', name):
            return 'lower'
        return None
    if re.search(r'upper|top', name, re.I):
        return 'upper'
    if re.search(r'lower|bot', name, re.I):
        return 'lower'
    return None


def base_deform(bone):
    """deform flag as exported by Herosaver (connecting joints are False)"""
    return bool(bone['deform']) if 'deform' in bone.keys() else True


def auto_weight(meshes, arm, deform_bones):
    """parent meshes to arm with automatic weights, using only `deform_bones`; returns meshes left without weights"""
    if not meshes or not deform_bones:
        return list(meshes)
    for b in arm.data.bones:
        b.use_deform = b.name in deform_bones
    bpy.ops.object.select_all(action='DESELECT')
    for m in meshes:
        m.select_set(True)
    arm.select_set(True)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.parent_set(type='ARMATURE_AUTO')
    failed = []
    for m in meshes:
        names = {g.index: g.name for g in m.vertex_groups if g.name in deform_bones}
        if not any(g.group in names and g.weight > 0 for v in m.data.vertices for g in v.groups):
            failed.append(m)
    return failed


def nearest_bone_weights(mesh, arm, deform_bones):
    """fallback when bone heat fails: every vertex fully on its nearest bone segment"""
    from mathutils.geometry import intersect_point_line
    to_arm = arm.matrix_world.inverted() @ mesh.matrix_world
    bones = [arm.data.bones[n] for n in deform_bones]
    groups = {}
    for v in mesh.data.vertices:
        co = to_arm @ v.co
        best, best_d = None, None
        for b in bones:
            pt, t = intersect_point_line(co, b.head_local, b.tail_local)
            if t < 0:
                pt = b.head_local
            elif t > 1:
                pt = b.tail_local
            d = (pt - co).length_squared
            if best_d is None or d < best_d:
                best, best_d = b.name, d
        if best not in groups:
            groups[best] = mesh.vertex_groups.get(best) or mesh.vertex_groups.new(name=best)
        groups[best].add([v.index], 1.0, 'REPLACE')


def bone_side(name):
    """'L' / 'R' for limb bones (legL_, armR_, fingerL_, earR_ ...), else None"""
    m = SIDE_BONE_RE.search(name)
    return m.group(1) if m else None


def fix_sides(mesh, arm, margin_ratio=0.02):
    """Bone heat sometimes leaks weight across the body (left leg bones on the right leg). Remove the weights
    of left bones from vertices clearly on the right half and vice versa, then normalize. Returns vertices fixed."""
    sides = {g.index: bone_side(g.name) for g in mesh.vertex_groups}
    if not any(sides.values()):
        return 0
    # which armature axis separates left from right (humans: +X is left; the animals may lie differently)
    from mathutils import Vector
    lefts = [b.head_local for b in arm.data.bones if bone_side(b.name) == 'L']
    rights = [b.head_local for b in arm.data.bones if bone_side(b.name) == 'R']
    if not lefts or not rights:
        return 0
    delta = sum(lefts, Vector()) / len(lefts) - sum(rights, Vector()) / len(rights)
    axis = max(range(3), key=lambda i: abs(delta[i]))
    heads = [b.head_local for b in arm.data.bones]
    size = max((max(h[i] for h in heads) - min(h[i] for h in heads)) for i in range(3)) or 1.0
    if abs(delta[axis]) < 0.05 * size:
        return 0  # left and right bones don't separate clearly
    sign = 1 if delta[axis] > 0 else -1
    margin = margin_ratio * size
    to_arm = arm.matrix_world.inverted() @ mesh.matrix_world
    groups = mesh.vertex_groups
    fixed = 0
    for v in mesh.data.vertices:
        x = (to_arm @ v.co)[axis] * sign
        if abs(x) < margin:
            continue
        wrong = 'R' if x > 0 else 'L'
        ws = [(g.group, g.weight) for g in v.groups if g.weight > 0]
        bad = [gi for gi, w in ws if sides.get(gi) == wrong]
        if not bad:
            continue
        keep = [(gi, w) for gi, w in ws if sides.get(gi) != wrong]
        total = sum(w for _, w in keep)
        if total <= 0:
            continue  # nothing else holds the vertex: leave it
        for gi in bad:
            groups[gi].remove([v.index])
        for gi, w in keep:
            groups[gi].add([v.index], w / total, 'REPLACE')
        fixed += 1
    return fixed


HELD_RE = re.compile(r'^item([LR])$', re.I)


def held_by(mesh, arm):
    """Bone a part hangs on rigidly. Heroforge keeps some parts in the space of a bone that sits at the origin
    in bind pose (so the mesh sits at the origin too): a held item on the hand's attach bone
    (itemR -> main_handR_attach_...), wings on their wing bone (hawkWingL -> wingL_offset_...)."""
    name = base_name(mesh)
    m = HELD_RE.search(name)
    if m:
        side = m.group(1).upper()
        return next((b.name for b in arm.data.bones if re.search(rf'hand{side}_attach', b.name)), None)
    low = name.lower()
    for b in arm.data.bones:
        if b.head_local.length > 1e-3 or b.children or TEETH_RE.search(b.name):
            continue  # a bone chain (ears, tail) bends: those parts get automatic weights instead
        stem = b.name.split('_')[0].lower()  # wingL_offset_5002 -> wingl
        if len(stem) > 3 and low.endswith(stem):
            return b.name
    return None


def make_rigid(mesh):
    """put every vertex fully on the vertex group with the largest total weight; returns that group's name"""
    totals = {}
    for v in mesh.data.vertices:
        for g in v.groups:
            totals[g.group] = totals.get(g.group, 0.0) + g.weight
    if not totals:
        return None
    best = max(totals, key=totals.get)
    name = mesh.vertex_groups[best].name
    for g in list(mesh.vertex_groups):
        if g.name != name:
            mesh.vertex_groups.remove(g)
    mesh.vertex_groups[name].add(list(range(len(mesh.data.vertices))), 1.0, 'REPLACE')
    return name


def bind_armature(context, arm, meshes, rebind=False, items=()):
    """automatic weights for one armature; ear/teeth/wing/tail/saddle bones only for ear/teeth/wing/tail/saddle meshes"""
    report = {'bound': 0, 'special': 0, 'fallback': []}
    meshes = [m for m in meshes if m.type == 'MESH' and not (m.parent and m.parent_type == 'BONE')]
    if not rebind:
        meshes = [m for m in meshes if not any(x.type == 'ARMATURE' for x in m.modifiers)]
    else:
        for m in meshes:
            for x in [x for x in m.modifiers if x.type == 'ARMATURE']:
                m.modifiers.remove(x)
            m.vertex_groups.clear()
            if m.parent:
                w = m.matrix_world.copy()
                m.parent = None
                m.matrix_world = w
    if not meshes:
        return report

    original = {b.name: b.use_deform for b in arm.data.bones}
    # sorted into bone collections: the checkboxes decide; otherwise Herosaver's export flag
    deform = {b.name for b in arm.data.bones if (b.use_deform if len(b.collections) else base_deform(b))}
    rigid_only = {n for n in deform if NO_WEIGHTS.search(n)}
    special = {n: special_kind(n) for n in deform}
    normal_bones = {n for n in deform if not special[n] and n not in rigid_only}

    reorient_bones(context, arm)
    pose_position = arm.data.pose_position
    arm.data.pose_position = 'REST'
    hidden = [o for o in meshes + [arm] if o.hide_get() or o.hide_viewport]
    for o in hidden:
        o.hide_set(False)
        o.hide_viewport = False
    try:
        normal_meshes, special_meshes, held = [], [], []
        for m in meshes:
            hand = held_by(m, arm)
            if hand:
                held.append((m, hand))
                continue
            kind = special_kind(base_name(m))
            bones = {n for n in deform if special[n] == kind} if kind else set()
            if kind in ('ear', 'wing') and side_of(base_name(m)):
                sided = {n for n in bones if side_of(n) == side_of(base_name(m))}
                bones = sided or bones
            if kind == 'teeth' and jaw_of(base_name(m), False):
                row = {n for n in bones if jaw_of(n, True) == jaw_of(base_name(m), False)}
                bones = row or bones
            if bones:
                special_meshes.append((m, bones))
            else:
                normal_meshes.append(m)

        jobs = [(normal_meshes, normal_bones)] + [([m], bones) for m, bones in special_meshes]
        for group, bones in jobs:
            failed = auto_weight(group, arm, bones)
            for m in failed:
                nearest_bone_weights(m, arm, bones)
                report['fallback'].append(m.name)
        report['side_fixed'] = sum(fix_sides(m, arm) for m in normal_meshes)
        # held / carried items move rigidly with the bone that carries most of their weight
        for m in normal_meshes:
            if m in items and make_rigid(m):
                report.setdefault('rigid_items', []).append(m.name)
        for m, hand in held:
            # held weapons live in the attach bone's space (it sits at the origin in bind pose)
            bpy.ops.object.select_all(action='DESELECT')
            m.select_set(True)
            arm.select_set(True)
            context.view_layer.objects.active = arm
            bpy.ops.object.parent_set(type='ARMATURE_NAME')
            for g in list(m.vertex_groups):
                m.vertex_groups.remove(g)
            m.vertex_groups.new(name=hand).add(list(range(len(m.data.vertices))), 1.0, 'REPLACE')
            report.setdefault('held', []).append(f'{m.name}->{hand}')
        report['bound'] = len(normal_meshes) + len(held)
        report['special'] = len(special_meshes)
    finally:
        for b in arm.data.bones:
            # every exported deform bone deforms again; the vertex groups keep ear/teeth/wing/tail/saddle bones on their meshes
            b.use_deform = b.name in deform if b.name in original else b.use_deform
        arm.data.pose_position = pose_position
        for o in hidden:
            o.hide_set(True)
    return report


item_meshes = set()


def bind_targets(context):
    """[(tpose armature, meshes)]: the meshes of the armature's collection; 'items' go to the human"""
    item_meshes.clear()
    result = []
    human = None
    for o in context.scene.objects:
        info = armature_info(o)
        if not info or info[1] != 'TPose':
            continue
        coll = o.users_collection[0] if o.users_collection else None
        meshes = [m for m in (coll.objects if coll else []) if m.type == 'MESH']
        if coll and re.sub(r'\.\d{3}$', '', coll.name) == 'baseplate':
            # the base itself stays static, only a base item (e.g. a rock or animal on the base) is bound
            meshes = [m for m in meshes if ITEM_RE.search(base_name(m))]
        result.append((o, meshes))
        if info[0] == HUMAN:
            human = (o, coll)
    if human and human[1]:
        parent = next((c for c in bpy.data.collections if human[1].name in c.children), None)
        siblings = parent.children if parent else []
        items = next((c for c in siblings if re.sub(r'\.\d{3}$', '', c.name) == 'items'), None)
        if items:
            for arm, meshes in result:
                if arm == human[0]:
                    meshes.extend(m for m in items.objects if m.type == 'MESH')
                    item_meshes.update(m for m in items.objects if m.type == 'MESH')
    return result


class HEROSAVER_OT_bind(bpy.types.Operator):
    """Parent the meshes of each creature's collection to its _TPose armature with automatic weights.
Ear, teeth, wing, tail and saddle bones only deform their own meshes"""
    bl_idname = 'herosaver.bind'
    bl_label = 'Bind with Automatic Weights'
    bl_options = {'REGISTER', 'UNDO'}

    rigid_items: BoolProperty(name='Rigid items', default=True,
                              description='Items (weapons, back and belt items) follow only the one bone that carries them')
    rebind: BoolProperty(name='Rebind', default=False,
                         description='Also rebind meshes that already have an armature (their weights are replaced)')

    def execute(self, context):
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        targets = bind_targets(context)
        if not targets:
            self.report({'ERROR'}, 'No "<name>_TPose" armature found. Import and sort first')
            return {'CANCELLED'}
        total, special, fallback = 0, 0, []
        for arm, meshes in targets:
            r = bind_armature(context, arm, meshes, self.rebind, item_meshes if self.rigid_items else ())
            total += r['bound'] + r['special']
            special += r['special']
            fallback += r['fallback']
            print(f'[herosaver] {arm.name}: {r}')
        msg = f'Herosaver: bound {total} meshes ({special} ear/teeth/wing/tail/saddle) to {len(targets)} armature(s)'
        if fallback:
            msg += f'; nearest-bone weights for {", ".join(fallback)} (bone heat failed)'
        self.report({'WARNING'} if fallback else {'INFO'}, msg)
        return {'FINISHED'}


def strip_environment_cube(bm, matrix_world, scale_ratio_threshold=3.0, corner_tol_ratio=0.02):
    """If `bm` represents a gigantic environment cube, delete only its 8 corner vertices
    and keep all other vertices/geometry intact. Returns number of vertices removed."""
    from mathutils import Vector

    if len(bm.verts) < 8:
        return 0

    world_coords = [matrix_world @ v.co for v in bm.verts]
    mins = [min(p[i] for p in world_coords) for i in range(3)]
    maxs = [max(p[i] for p in world_coords) for i in range(3)]
    extents = [maxs[i] - mins[i] for i in range(3)]
    max_extent = max(extents)
    if max_extent <= 0.0:
        return 0

    corners = [
        Vector((x, y, z))
        for x in (mins[0], maxs[0])
        for y in (mins[1], maxs[1])
        for z in (mins[2], maxs[2])
    ]

    tol = max_extent * corner_tol_ratio
    cube_verts = set()
    for corner in corners:
        best_v = None
        best_dist = tol
        for v, wco in zip(bm.verts, world_coords):
            d = (wco - corner).length
            if d <= best_dist:
                best_dist = d
                best_v = v
        if best_v is not None:
            cube_verts.add(best_v)

    # A cube spans all 8 corners of its bounding box
    if len(cube_verts) < 8:
        return 0

    before_count = len(bm.verts)
    bmesh.ops.delete(bm, geom=list(cube_verts), context='VERTS')
    return before_count - len(bm.verts)

def clean_meshes(meshes, merge_distance=0.0001, quads=True, face_angle=40.0, shape_angle=40.0, remove_env_cube=True):
    """Remove environment cube corner vertices (if present), merge vertices by distance,
    then join triangles to quads; returns (vertices removed, faces before, after)"""
    import bmesh
    from math import radians
    from mathutils import Vector

    env_target = None
    if remove_env_cube and len(meshes) > 1:
        def max_dim(m):
            bb = [m.matrix_world @ Vector(m.bound_box[i]) for i in range(8)]
            return max(
                max(p[axis] for p in bb) - min(p[axis] for p in bb)
                for axis in range(3)
            )

        ranked = sorted(meshes, key=max_dim, reverse=True)
        biggest_dim = max_dim(ranked[0])
        second_dim = max_dim(ranked[1])
        if second_dim <= 0.0 or biggest_dim >= 3.0 * second_dim:
            env_target = ranked[0]

    removed = before = after = 0
    for m in meshes:
        bm = bmesh.new()
        bm.from_mesh(m.data)
        verts = len(bm.verts)
        before += len(bm.faces)
        if m is env_target:
            strip_environment_cube(bm, m.matrix_world)
        # merging first connects the triangles, so the quad pass can join across former seams
        if merge_distance > 0:
            bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=merge_distance)
        if quads:
            bmesh.ops.join_triangles(bm, faces=bm.faces, angle_face_threshold=radians(face_angle),
                                     angle_shape_threshold=radians(shape_angle),
                                     cmp_seam=False, cmp_sharp=False, cmp_uvs=False, cmp_vcols=False, cmp_materials=True)
        removed += verts - len(bm.verts)
        after += len(bm.faces)
        bm.to_mesh(m.data)
        bm.free()
        m.data.update()
    return removed, before, after


def cleanable_meshes(context, objects):
    shapes = {pb.custom_shape for o in context.scene.objects if o.type == 'ARMATURE' for pb in o.pose.bones if pb.custom_shape}
    seen, result = set(), []
    for o in objects:
        if o.type != 'MESH' or o in shapes or base_name(o).endswith('_placeholder'):
            continue
        if o.data in seen:
            continue
        seen.add(o.data)
        result.append(o)
    return result

class HEROSAVER_OT_clean(bpy.types.Operator):
    """Merge vertices by distance and turn triangles into quads on every mesh (selected ones, or all if none are selected)"""
    bl_idname = 'herosaver.clean'
    bl_label = 'Clean Meshes'
    bl_options = {'REGISTER', 'UNDO'}

    merge_distance: FloatProperty(name='Merge Distance', default=0.0001, min=0.0, precision=5, unit='LENGTH')
    quads: BoolProperty(name='Triangles to Quads', default=True)
    face_angle: FloatProperty(name='Max Face Angle', default=40.0, min=0.0, max=180.0,
                              description='Only join triangles whose normals differ less (degrees)')
    shape_angle: FloatProperty(name='Max Shape Angle', default=40.0, min=0.0, max=180.0,
                               description='Only join triangles that give a reasonably square quad (degrees)')
    remove_env_cube: BoolProperty(name='Remove Environment Cube', default=True,
                                  description='Delete only the 8 corner vertices of a gigantic environment cube on the largest mesh')

    def execute(self, context):
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        meshes = cleanable_meshes(context, list(context.selected_objects) or list(context.scene.objects))
        removed, before, after = clean_meshes(
            meshes, self.merge_distance, self.quads, self.face_angle, self.shape_angle, self.remove_env_cube
        )
        self.report({'INFO'}, f'Herosaver: {len(meshes)} meshes, {removed} vertices merged, faces {before} -> {after}')
        return {'FINISHED'}


def remove_bones(context, arm, pattern):
    """delete the bones of `arm` whose name matches `pattern`; their children move up to the next kept
    ancestor, objects hanging on a deleted bone keep their place on that ancestor. Returns the count."""
    if isinstance(pattern, str):
        rx = re.compile(pattern, re.I)
        doomed = {b.name for b in arm.data.bones if rx.search(b.name)}
    else:
        doomed = {b.name for b in arm.data.bones if pattern(b.name)}
    if not doomed:
        return 0

    def kept_ancestor(bone):
        while bone is not None and bone.name in doomed:
            bone = bone.parent
        return bone.name if bone else None

    moves = []
    for o in arm.children:
        if o.parent_type == 'BONE' and o.parent_bone in doomed:
            moves.append((o, kept_ancestor(arm.data.bones[o.parent_bone]), o.matrix_world.copy()))
    hidden = arm.hide_get() or arm.hide_viewport
    arm.hide_set(False)
    arm.hide_viewport = False
    bpy.ops.object.select_all(action='DESELECT')
    arm.select_set(True)
    context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode='EDIT')
    eb = arm.data.edit_bones
    for name in doomed:
        b = eb.get(name)
        if b is None:
            continue
        parent = b.parent
        while parent is not None and parent.name in doomed:
            parent = parent.parent
        for c in b.children:
            c.parent = parent
    for name in doomed:
        b = eb.get(name)
        if b is not None:
            eb.remove(b)
    bpy.ops.object.mode_set(mode='OBJECT')
    for o, bone, world in moves:
        if bone:
            o.matrix_world = world
            parent_to_bone(o, arm, bone)
        else:
            o.parent = None
            o.matrix_world = world
    # vertex groups of deleted bones on meshes bound to this armature
    for o in context.scene.objects:
        if o.type == 'MESH' and any(x.type == 'ARMATURE' and x.object == arm for x in o.modifiers):
            for g in [g for g in o.vertex_groups if g.name in doomed]:
                o.vertex_groups.remove(g)
    if hidden:
        arm.hide_set(True)
    if arm.get('herosaver_oriented'):
        reorient_bones(context, arm, force=True)
    return len(doomed)


class HEROSAVER_OT_remove_bones(bpy.types.Operator):
    """Delete bones by name from every _TPose and _Pose armature (default: the skirt bones "skrt...")"""
    bl_idname = 'herosaver.remove_bones'
    bl_label = 'Remove Bones'
    bl_options = {'REGISTER', 'UNDO'}

    pattern: StringProperty(name='Bone names', default='skrt',
                            description='Regular expression (case-insensitive) matched against the bone names')

    def execute(self, context):
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        try:
            re.compile(self.pattern)
        except re.error as e:
            self.report({'ERROR'}, f'Invalid pattern: {e}')
            return {'CANCELLED'}
        if not self.pattern:
            return {'CANCELLED'}
        total, arms = 0, 0
        for o in list(context.scene.objects):
            if armature_info(o):
                n = remove_bones(context, o, self.pattern)
                total += n
                arms += bool(n)
        self.report({'INFO'}, f'Herosaver: removed {total} bones from {arms} armature(s)')
        return {'FINISHED'}


# kept for rigid parts only, they get no automatic weights
NO_WEIGHTS = re.compile(r'eye[LR]_rotate|_attach_|_snap_|main_head_02_', re.I)
SIDE_BONE_RE = re.compile(r'[a-z]([LR])_')
JAW_RE = re.compile(r'(?:^|_)jaw_', re.I)
# children that don't tell which way their parent bone points
NO_DIRECTION = re.compile(r'eye[LR]_rotate|_attach_|_snap_|teeth', re.I)



# Bone categories (bone collections). First match wins. Unchecked categories are hidden and don't deform.
CORE_HUMAN = re.compile(
    r'^main_(COG|hips|spine_0[123]|neck_0[123]|neck_01_height|head_0[12]|jaw_01|clav[LR]_0[12]|arm[LR]_0[123]'
    r'|hand[LR]_01|finger[LR]_0[1-5]_0[12]|leg[LR]_offset|leg[LR]_0[12]|knee[LR]_0[12]|ankle[LR]_01_height'
    r'|toe[LR]_01_height)_\d+_bind_jnt$')
BONE_CATEGORIES = [
    # (name, pattern, checked by default)
    ('Ears', r'(?:^|_)ear[LR]?_|Ear', True),
    ('Teeth', r'(?i)teeth|tooth', True),
    ('Eyes', r'eye[LR]_(rotate|placement)', True),
    ('Attach', r'(?i)attach|snap|transform|rider|kitbash', True),
    ('Core', CORE_HUMAN.pattern, True),
    ('Toes', r'Toe[LR]_', False),
    ('Skirt', r'(?i)skrt|skirt', False),
    ('Twist', r'(?i)twist', True),
    ('Fat', r'(?i)fat|belly|gut|waist', False),
    ('Muscle', r'(?i)muscle|muscularity|bicep|deltoid', False),
    ('Curves', r'(?i)curves|butt|booty|cup', False),
    ('Thickness', r'(?i)thickness', False),
    ('Shape', r'(?i)height|length|offset|posture|scale|build|slider|holding|hold|_bot_', False),
    ('Face', r'(?i)eyeRig|faceBot|lid|jaw[LR]|brow|cheek|lip|mouth|nose', True),
    ('Helmet', r'(?i)helm', True),
]
CATEGORY_RE = [(n, re.compile(p), d) for n, p, d in BONE_CATEGORIES]
CATEGORY_DEFAULT = {n: d for n, _, d in BONE_CATEGORIES}
CATEGORY_DEFAULT['Other'] = True


# body-shape helper categories only make sense for the human rig; on animals e.g. "wingL_offset" is the wing
HUMAN_ONLY = {'Toes', 'Twist', 'Fat', 'Muscle', 'Curves', 'Thickness', 'Shape'}


def bone_category(name, human=True):
    for cat, rx, _ in CATEGORY_RE:
        if not human and cat in HUMAN_ONLY:
            continue
        if rx.search(name):
            return cat
    # human helper bones nobody named above; the animals' own bones are their core
    return 'Other' if human and name.startswith('main_') else 'Core'


def herosaver_armatures(context):
    return [o for o in context.scene.objects if armature_info(o)]


def category_enabled(context, cat):
    item = context.scene.herosaver_categories.get(cat)
    return item.enabled if item else CATEGORY_DEFAULT.get(cat, False)


def apply_category(context, cat, enabled):
    """show/hide one bone collection on every Herosaver armature; hidden bones don't deform"""
    for arm in herosaver_armatures(context):
        coll = arm.data.collections.get(cat)
        if coll is None:
            continue
        coll.is_visible = enabled
        for b in coll.bones:
            # Heroforge itself skins with the helper bones and flags many main joints (knee, thigh, ...) as
            # non-deforming; for automatic weights a checked category simply deforms
            b.use_deform = enabled


def _category_update(self, context):
    apply_category(context, self.name, self.enabled)


class HerosaverCategory(bpy.types.PropertyGroup):
    # name: the bone collection
    enabled: BoolProperty(name='Use', default=True, update=_category_update,
                          description='Checked: visible and deforming. Unchecked: hidden, no automatic weights')
    count: bpy.props.IntProperty()


def sort_bones(context, arms):
    """sort the bones of `arms` into bone collections and refresh the panel checkboxes; returns the checkbox items"""
    order = [n for n, _, _ in BONE_CATEGORIES] + ['Other']
    counts = {}
    for arm in arms:
        colls = arm.data.collections
        human = any(b.name.startswith('main_COG') for b in arm.data.bones)
        for b in arm.data.bones:
            cat = bone_category(b.name, human)
            for c in list(b.collections):
                c.unassign(b)
            coll = colls.get(cat) or colls.new(cat)
            coll.assign(b)
            if armature_info(arm)[1] == 'TPose':
                counts[cat] = counts.get(cat, 0) + 1
        for c in list(colls):
            if not c.bones and c.name not in order:
                colls.remove(c)
    items = context.scene.herosaver_categories
    previous = {i.name: i.enabled for i in items}
    items.clear()
    for cat in order:
        if cat not in counts:
            continue
        item = items.add()
        item.name = cat
        item.count = counts[cat]
        item['enabled'] = previous.get(cat, CATEGORY_DEFAULT.get(cat, False))  # no update storm
        apply_category(context, cat, item.enabled)
    return items


class HEROSAVER_OT_sort_bones(bpy.types.Operator):
    """Sort the bones of every _TPose / _Pose armature into bone collections (Core, Skirt, Fat, Muscle, ...).
Nothing is deleted; unchecked collections are hidden and don't deform"""
    bl_idname = 'herosaver.sort_bones'
    bl_label = 'Sort Bones'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        arms = herosaver_armatures(context)
        if not arms:
            self.report({'ERROR'}, 'No "<name>_TPose" / "<name>_Pose" armature found. Import and sort first')
            return {'CANCELLED'}
        items = sort_bones(context, arms)
        off = sum(i.count for i in items if not i.enabled)
        self.report({'INFO'}, f'Herosaver: {sum(i.count for i in items)} bones in {len(items)} collections, '
                              f'{off} hidden and non-deforming')
        return {'FINISHED'}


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
    fix_bones: BoolProperty(name='Fix bone orientation', default=True,
                            description='Point the _TPose bones along their chain (legs downwards) instead of the glTF axis')
    clean: BoolProperty(name='Clean meshes', default=True,
                        description='Merge vertices by distance and turn triangles into quads')
    organize: BoolProperty(name='Sort into collections', default=True,
                           description='Run "Sort into Collections" right after the import')

    def execute(self, context):
        before = set(bpy.data.objects)
        result = bpy.ops.import_scene.gltf(filepath=self.filepath)
        if 'FINISHED' not in result:
            return result
        if self.clean:
            clean_meshes(cleanable_meshes(context, [o for o in bpy.data.objects if o not in before]))
        if not self.organize:
            context.scene['herosaver_title'] = os.path.splitext(os.path.basename(self.filepath))[0]
            return {'FINISHED'}
        new = [o for o in bpy.data.objects if o not in before]
        title = os.path.splitext(os.path.basename(self.filepath))[0]
        counts, attached, removed = organize(context, new, title, self.remove_rig, self.remove_placeholders, self.attach_rigid, self.fix_bones)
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
    fix_bones: BoolProperty(name='Fix bone orientation', default=True,
                            description='Point the _TPose bones along their chain (legs downwards) instead of the glTF axis')
    title: StringProperty(name='Collection', default='', description='Name of the parent collection (default: file name)')

    def execute(self, context):
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        objs = list(context.selected_objects) or list(context.scene.objects)
        # include the children of selected armatures
        for o in list(objs):
            objs.extend(c for c in o.children_recursive if c not in objs)
        title = self.title or context.scene.get('herosaver_title') or 'Herosaver'
        counts, attached, removed = organize(context, objs, title, self.remove_rig, self.remove_placeholders, self.attach_rigid, self.fix_bones)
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


def key_pose(arm, frame):
    """store the current pose as keyframes in an action "<armature>_OnScreenPose" (the rest pose stays the T-pose)"""
    if arm.animation_data is None:
        arm.animation_data_create()
    name = f'{arm.name}_OnScreenPose'
    action = bpy.data.actions.get(name) or bpy.data.actions.new(name)
    arm.animation_data.action = action
    for pb in arm.pose.bones:
        pb.rotation_mode = 'QUATERNION'
        for path in ('location', 'rotation_quaternion', 'scale'):
            pb.keyframe_insert(path, frame=frame, group=pb.name)


class HEROSAVER_OT_pose(bpy.types.Operator):
    """Pose every _TPose armature like its _Pose armature (the on-screen pose). Only the pose changes,
the rest pose stays the T-pose; the pose is keyed into an action <armature>_OnScreenPose"""
    bl_idname = 'herosaver.pose'
    bl_label = 'On-screen Pose'
    bl_options = {'REGISTER', 'UNDO'}

    keyframe: BoolProperty(name='Insert keyframes', default=True,
                           description='Store the pose as keyframes on the current frame')

    def execute(self, context):
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        pairs = tpose_pairs(context)
        for tpose, pose in pairs:
            tpose.data.pose_position = 'POSE'
            pose_like(tpose, pose)
            if self.keyframe:
                key_pose(tpose, context.scene.frame_current)
        self.report({'INFO'}, f'Herosaver: posed {len(pairs)} armature(s); rest pose unchanged (T-pose)')
        return {'FINISHED'}


class HEROSAVER_OT_rest(bpy.types.Operator):
    """Switch every _TPose armature between its rest position (T-pose) and its pose. Nothing is changed or lost"""
    bl_idname = 'herosaver.rest'
    bl_label = 'Rest / Pose'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        arms = [t for t, _ in tpose_pairs(context)]
        to_rest = any(a.data.pose_position == 'POSE' for a in arms)
        for a in arms:
            a.data.pose_position = 'REST' if to_rest else 'POSE'
        context.view_layer.update()
        self.report({'INFO'}, f'Herosaver: {"rest position (T-pose)" if to_rest else "pose position"}')
        return {'FINISHED'}


def non_manifold_edges(mesh):
    """edges and vertices the Manifold solver refuses: an edge needs exactly two faces with matching winding
    (is_contiguous, a flipped neighbour counts too), a vertex one closed fan (no bow-ties)"""
    bm = bmesh.new()
    bm.from_mesh(mesh)
    count = sum(1 for e in bm.edges if not e.is_contiguous) + sum(1 for v in bm.verts if not v.is_manifold)
    bm.free()
    return count


def apply_modifier_copy(ob, kind, **settings):
    """evaluate `ob` with one extra modifier and keep the result as its mesh"""
    mod = ob.modifiers.new('Herosaver ' + kind.title(), kind)
    for k, v in settings.items():
        setattr(mod, k, v)
    dg = bpy.context.evaluated_depsgraph_get()
    result = bpy.data.meshes.new_from_object(ob.evaluated_get(dg), depsgraph=dg)
    ob.modifiers.remove(mod)
    old = ob.data
    ob.data = result
    bpy.data.meshes.remove(old)


def close_mesh(ob, thickness):
    """Make a copy watertight for the Manifold solver (it refuses open meshes): merge duplicate vertices and
    fill the holes (neck, sleeves, ...); what is still open (hair cards, cloth flaps) gets a thin Solidify;
    what still isn't closed (overlapping sheets) is voxel-remeshed. Returns how it was closed."""
    if not non_manifold_edges(ob.data):
        return 'closed'
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-5)
    bmesh.ops.holes_fill(bm, edges=[e for e in bm.edges if e.is_boundary], sides=0)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)  # consistent winding, the fill faces included
    bm.to_mesh(ob.data)
    bm.free()
    if not non_manifold_edges(ob.data):
        return 'filled'
    backup = ob.data.copy()
    apply_modifier_copy(ob, 'SOLIDIFY', thickness=thickness, offset=0, use_even_offset=True, use_rim=True)
    if not non_manifold_edges(ob.data):
        bpy.data.meshes.remove(backup)
        return 'solidified'
    old = ob.data
    ob.data = backup
    bpy.data.meshes.remove(old)
    apply_modifier_copy(ob, 'SOLIDIFY', thickness=thickness, offset=0, use_rim=True)
    apply_modifier_copy(ob, 'REMESH', mode='VOXEL', voxel_size=thickness, use_smooth_shade=True)
    return 'remeshed' if ob.data.vertices and not non_manifold_edges(ob.data) else 'open'


def world_bounds(obs):
    pts = [o.matrix_world @ v.co for o in obs for v in o.data.vertices]
    return [min(p[i] for p in pts) for i in range(3)], [max(p[i] for p in pts) for i in range(3)]


def covers(result, bounds, tolerance=0.02):
    """True if the bounding box of `result` reaches (almost) every side of `bounds` (the box of all parts)"""
    if not result.data.vertices:
        return False
    (lo, hi), (plo, phi) = world_bounds([result]), bounds
    size = max(phi[i] - plo[i] for i in range(3)) or 1.0
    return all(lo[i] <= plo[i] + tolerance * size and hi[i] >= phi[i] - tolerance * size for i in range(3))


def union_apply(context, target, parts_coll, solver, bounds):
    """unite `target` with the meshes of `parts_coll` (Boolean union, applied). Returns an error or None;
    on an error the modifier is removed again, so it doesn't stay behind and warn on every redraw"""
    mod = target.modifiers.new('Herosaver Union', 'BOOLEAN')
    mod.operation = 'UNION'
    mod.operand_type = 'COLLECTION'
    mod.collection = parts_coll
    mod.solver = solver
    name = mod.name
    context.view_layer.update()
    error = None
    with context.temp_override(object=target, active_object=target, selected_objects=[target]):
        try:
            bpy.ops.object.modifier_apply(modifier=name)
        except RuntimeError as e:
            error = str(e).strip()
    left = target.modifiers.get(name)
    if left is not None:  # not applied (e.g. "Cannot execute, non-manifold inputs")
        target.modifiers.remove(left)
        return error or f'the {solver.title()} solver refused the parts'
    if error is None and non_manifold_edges(target.data):
        error = 'the result is not manifold'
    if error is None and not covers(target, bounds):
        # the solver can give up and return only the first mesh: keep the parts then, so nothing is lost
        error = 'the result does not cover all parts'
    return error


def merge_meshes(context, sources, solver='MANIFOLD', name='Herosaver_Merged', close=True, thickness=0.003,
                 subdivision=0):
    """Copy `sources` as they look now (armature and other modifiers applied) into a new collection, unite
    the copies with one Boolean (union) modifier and apply it. The originals stay untouched.
    Returns (merged object, number of parts, error or None)."""
    dg = context.evaluated_depsgraph_get()
    coll = bpy.data.collections.new(name)
    context.scene.collection.children.link(coll)
    parts_coll = bpy.data.collections.new(name + '_parts')
    coll.children.link(parts_coll)
    copies = []
    for src in sources:
        mesh = bpy.data.meshes.new_from_object(src.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
        if not mesh.vertices:
            bpy.data.meshes.remove(mesh)
            continue
        mesh.transform(src.matrix_world)  # world space: no parent, no object transform to carry along
        ob = bpy.data.objects.new(base_name(src) + '_posed', mesh)
        parts_coll.objects.link(ob)
        copies.append(ob)
    if subdivision > 0:
        for ob in copies:
            if not NO_SUBDIV_RE.match(ob.name):
                apply_modifier_copy(ob, 'SUBSURF', levels=subdivision, render_levels=subdivision)
    if close:
        for ob in copies:
            ob['herosaver_closed'] = close_mesh(ob, thickness)
    # the Manifold solver does nothing at all if one operand is open: keep those parts out of the union
    left_out = [o for o in copies if non_manifold_edges(o.data)] if solver == 'MANIFOLD' else []
    for ob in left_out:
        parts_coll.objects.unlink(ob)
        coll.objects.link(ob)
    copies = [o for o in copies if o not in left_out]
    if not copies:
        bpy.data.collections.remove(parts_coll)
        bpy.data.collections.remove(coll)
        return None, 0, 'no meshes that can be closed', left_out
    target = max(copies, key=lambda o: len(o.data.vertices))
    parts_coll.objects.unlink(target)
    coll.objects.link(target)
    target.name = name
    error = None
    if len(copies) > 1:
        bounds = world_bounds(copies)
        backup = target.data.copy()
        # Manifold first; if it refuses the parts, the slower Exact solver (it copes with what Manifold rejects)
        for s in [solver] + (['EXACT'] if solver == 'MANIFOLD' else []):
            if s != solver:  # start the retry from the untouched target
                old = target.data
                target.data = backup.copy()
                bpy.data.meshes.remove(old)
            error = union_apply(context, target, parts_coll, s, bounds)
            if error is None:
                target['herosaver_solver'] = s
                break
        if error is None:
            bpy.data.meshes.remove(backup)
        else:  # keep the target as it was, next to its parts
            old = target.data
            target.data = backup
            bpy.data.meshes.remove(old)
    if error is None:
        for ob in [o for o in copies if o is not target]:
            mesh = ob.data
            bpy.data.objects.remove(ob, do_unlink=True)
            if mesh.users == 0:
                bpy.data.meshes.remove(mesh)
        bpy.data.collections.remove(parts_coll)
    return target, len(copies), error, left_out


class HEROSAVER_OT_merge(bpy.types.Operator):
    """Copy every visible mesh (or the selected ones) in its current pose into a new collection and unite
    the copies into one manifold mesh (Boolean union, Manifold solver). The originals stay as they are"""
    bl_idname = 'herosaver.merge'
    bl_label = 'Merge into One Mesh'
    bl_options = {'REGISTER', 'UNDO'}

    selected_only: BoolProperty(name='Selected only', default=False,
                                description='Only the selected meshes (otherwise every visible mesh)')
    close: BoolProperty(name='Close open meshes', default=True,
                        description='Fill holes and give open sheets (hair cards, cloth) a thin thickness first: '
                                    'the Manifold solver ignores meshes that are not closed')
    subdivision: IntProperty(name='Subdivision', default=0, min=0, max=4,
                             description='Subdivision Surface level given to every mesh before the union')
    thickness: FloatProperty(name='Sheet thickness', default=0.003, min=1e-5, soft_max=0.05, precision=4,
                             description='Thickness given to open sheets (and voxel size for parts that need a remesh)')
    solver: EnumProperty(name='Solver', default='MANIFOLD',
                         items=[('MANIFOLD', 'Manifold', 'Fast; every part must be a closed (manifold) mesh'),
                                ('EXACT', 'Exact', 'Slower, also copes with open meshes'),
                                ('FLOAT', 'Float', 'Fastest, least robust')])

    def execute(self, context):
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        pool = context.selected_objects if self.selected_only else context.view_layer.objects
        sources = [o for o in pool if o.type == 'MESH' and o.visible_get()
                   and not any(c.name.startswith('Herosaver_Merged') for c in o.users_collection)]
        if not sources:
            self.report({'WARNING'}, 'Herosaver: no visible meshes to merge')
            return {'CANCELLED'}
        merged, parts, error, left_out = merge_meshes(context, sources, self.solver, close=self.close, thickness=self.thickness,
                                                       subdivision=self.subdivision)
        if merged is None:
            self.report({'WARNING'}, f'Herosaver: {error}')
            return {'CANCELLED'}
        if error:
            self.report({'WARNING'}, f'Herosaver: union failed ({error}); the {parts} posed copies are kept in '
                                     f'"{merged.users_collection[0].name}". Try Clean Meshes first or the Exact solver')
            return {'FINISHED'}
        for o in context.selected_objects:
            o.select_set(False)
        merged.select_set(True)
        context.view_layer.objects.active = merged
        msg = f'Herosaver: {parts} meshes united into "{merged.name}" ({len(merged.data.vertices)} vertices)'
        if merged.get('herosaver_solver') == 'EXACT' and self.solver != 'EXACT':
            msg += ' with the Exact solver (Manifold refused the parts)'
        if left_out:
            self.report({'WARNING'}, msg + f'; {len(left_out)} open mesh(es) kept apart next to it: '
                                           + ', '.join(o.name for o in left_out))
        else:
            self.report({'INFO'}, msg)
        return {'FINISHED'}

def one_click(context, filepath, subdivision=0):
    """Import a Herosaver GLB and run every step on it (clean, sort, sort bones, bind, on-screen pose, merge).
    Only the merged mesh is kept; everything the import created is deleted. Returns (merged, report)"""
    before = set(bpy.data.objects)
    colls_before = set(bpy.data.collections)
    arms_before = set(bpy.data.armatures)
    meshes_before = set(bpy.data.meshes)
    actions_before = set(bpy.data.actions)
    if 'FINISHED' not in bpy.ops.import_scene.gltf(filepath=filepath):
        return None, 'glTF import failed'
    new = [o for o in bpy.data.objects if o not in before]
    clean_meshes(cleanable_meshes(context, new), remove_env_cube=True)
    title = os.path.splitext(os.path.basename(filepath))[0]
    organize(context, new, title)
    new = [o for o in bpy.data.objects if o not in before]
    arms = [o for o in new if armature_info(o)]
    if arms:
        sort_bones(context, arms)
    for arm, meshes in bind_targets(context):
        if arm in new:
            bind_armature(context, arm, [m for m in meshes if m in new], False, item_meshes)
    pairs = [(t, p) for t, p in tpose_pairs(context) if t in new]
    for tpose, pose in pairs:
        tpose.data.pose_position = 'POSE'
        pose_like(tpose, pose)
    context.view_layer.update()
    sources = [o for o in new if o.type == 'MESH' and o.visible_get()]
    merged, parts, error, left_out = merge_meshes(context, sources, 'MANIFOLD', name=f'{title}_Herosaver_Merged',
                                                  subdivision=subdivision)
    if merged is None:
        return None, error
    keep = {merged, *left_out, *merged.users_collection[0].all_objects}  # on a failed union also the posed parts
    for o in [o for o in bpy.data.objects if o not in before and o not in keep]:
        bpy.data.objects.remove(o, do_unlink=True)
    for c in [c for c in bpy.data.collections if c not in colls_before]:
        if not c.all_objects or not any(o in keep for o in c.all_objects):
            bpy.data.collections.remove(c)
    for block, old in ((bpy.data.meshes, meshes_before), (bpy.data.armatures, arms_before),
                       (bpy.data.actions, actions_before)):
        for d in [d for d in block if d not in old and d.users == 0]:
            block.remove(d)
    # the merged mesh's collection straight under the scene
    coll = merged.users_collection[0]
    if coll.name not in context.scene.collection.children:
        for c in bpy.data.collections:
            if coll.name in c.children:
                c.children.unlink(coll)
        context.scene.collection.children.link(coll)
    msg = f'{parts} meshes united into "{merged.name}" ({len(merged.data.vertices)} vertices)'
    if merged.get('herosaver_solver') == 'EXACT':
        msg += ' with the Exact solver (Manifold refused the parts)'
    if error:
        msg = f'union failed ({error}); the posed copies are kept in "{coll.name}"'
    elif left_out:
        msg += f'; {len(left_out)} open mesh(es) kept apart: ' + ', '.join(o.name for o in left_out)
    return merged, msg

class HEROSAVER_OT_one_click(bpy.types.Operator, ImportHelper):
    """Import a Herosaver GLB and run all steps on it: clean, sort, sort bones, bind, on-screen pose and merge.
Only the merged mesh is left, every other mesh and armature of the import is deleted"""
    bl_idname = 'herosaver.one_click'
    bl_label = 'One Click Solution'
    bl_options = {'REGISTER', 'UNDO'}

    filename_ext = '.glb'
    filter_glob: StringProperty(default='*.glb;*.gltf', options={'HIDDEN'})

    def execute(self, context):
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        merged, msg = one_click(context, self.filepath, context.scene.herosaver_subdivision)
        if merged is None:
            self.report({'ERROR'}, f'Herosaver: {msg}')
            return {'CANCELLED'}
        for o in context.selected_objects:
            o.select_set(False)
        merged.select_set(True)
        context.view_layer.objects.active = merged
        self.report({'WARNING'} if 'failed' in msg or 'apart' in msg else {'INFO'}, f'Herosaver: {msg}')
        return {'FINISHED'}


class HEROSAVER_PT_panel(bpy.types.Panel):
    bl_label = 'Herosaver'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Herosaver'

    def draw(self, context):
        row = self.layout.row(align=True)
        row.operator(HEROSAVER_OT_one_click.bl_idname, text='One Click Solution', icon='PLAY')
        row.prop(context.scene, 'herosaver_subdivision', text='Subdivision')
        self.layout.separator()
        col = self.layout.column(align=True)
        op = col.operator(HEROSAVER_OT_import.bl_idname, text='1. Import GLB', icon='IMPORT')
        op.organize = False
        op.clean = False
        col.operator(HEROSAVER_OT_clean.bl_idname, text='2. Clean Meshes', icon='MOD_REMESH')
        col.operator(HEROSAVER_OT_organize.bl_idname, text='3. Sort into Collections', icon='OUTLINER_COLLECTION')
        col.operator(HEROSAVER_OT_sort_bones.bl_idname, text='4. Sort Bones', icon='BONE_DATA')
        items = context.scene.herosaver_categories
        if items:
            box = col.box()
            grid = box.grid_flow(columns=2, even_columns=True, align=True)
            for item in items:
                grid.prop(item, 'enabled', text=f'{item.name} ({item.count})')
        col.operator(HEROSAVER_OT_bind.bl_idname, text='5. Bind with Automatic Weights', icon='MOD_ARMATURE')
        row = col.row(align=True)
        row.operator(HEROSAVER_OT_pose.bl_idname, text='6. On-screen Pose', icon='ARMATURE_DATA')
        row.operator(HEROSAVER_OT_rest.bl_idname, icon='POSE_HLT')
        op = col.operator(HEROSAVER_OT_merge.bl_idname, text='7. Merge into One Mesh', icon='MOD_BOOLEAN')
        op.subdivision = context.scene.herosaver_subdivision


def menu_import(self, context):
    self.layout.operator(HEROSAVER_OT_import.bl_idname, text='Herosaver (.glb)')


classes = (HEROSAVER_OT_import, HEROSAVER_OT_clean, HEROSAVER_OT_organize, HEROSAVER_OT_remove_bones, HerosaverCategory, HEROSAVER_OT_sort_bones, HEROSAVER_OT_bind, HEROSAVER_OT_pose, HEROSAVER_OT_rest, HEROSAVER_OT_merge, HEROSAVER_OT_one_click, HEROSAVER_PT_panel)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.TOPBAR_MT_file_import.append(menu_import)
    bpy.types.Scene.herosaver_categories = bpy.props.CollectionProperty(type=HerosaverCategory)
    bpy.types.Scene.herosaver_subdivision = IntProperty(
        name='Subdivision', default=0, min=0, max=4,
        description='Subdivision Surface level of every mesh before they are merged into one (One Click and step 7)')


def unregister():
    bpy.types.TOPBAR_MT_file_import.remove(menu_import)
    del bpy.types.Scene.herosaver_categories
    del bpy.types.Scene.herosaver_subdivision
    for c in reversed(classes):
        bpy.utils.unregister_class(c)


if __name__ == '__main__':
    register()
