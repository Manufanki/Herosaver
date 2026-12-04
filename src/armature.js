// Export only the skeleton(s) of a character, in bind pose (usually T/A-pose) and/or the on-screen pose.
// No mesh data and no skin weights are read. Each skeleton becomes one armature.

import {
  Bone,
  BufferAttribute,
  BufferGeometry,
  Group,
  Matrix4,
  MeshBasicMaterial,
  Quaternion,
  Scene,
  Skeleton,
  SkinnedMesh,
  Vector3
} from 'three'
import { safeDecompose } from './safe'

const cleanName = (name, fallback) => (name || fallback).replace(/[[\]./:\s]/g, '_')

/**
 * options:
 *   scale: uniform scale (default 1)
 *   bones: 'deform' (default) - only bones that move geometry: bones referenced by the visible skinned
 *                               meshes (index with non-zero weight) plus bones rigid parts hang on
 *          'useful'           - skip helper bones the site marks as not useful
 *          'all'              - every bone
 *   (usefulOnly: true is an alias for bones: 'useful')
 *   frame: 'character' (default) - on-screen pose relative to the character (removes the site's turntable rotation/offset)
 *          'world'               - on-screen pose in the site's world space
 *   exclude: RegExp of bone names to leave out (default /faceCage/i: the ~950 face-control bones of the head;
 *            what they move, e.g. hair and eyebrows, is attributed to the nearest kept ancestor, the head).
 *            null keeps every bone.
 *   pose: 'both' (default) - every skeleton twice: "<name>_TPose" (bind pose) and "<name>_Pose" (on-screen pose)
 *         'bind'           - only the bind pose (T/A-pose)
 *         'current'        - only the on-screen pose
 *
 * returns a Scene with one Group per skeleton, each holding a bone tree and a tiny
 * placeholder SkinnedMesh (glTF importers only build an armature for a skin).
 */
export const buildArmatures = (object3d, options = {}) => {
  const scale = options.scale || 1
  const boneMode = options.bones || (options.usefulOnly ? 'useful' : 'deform')
  object3d.updateMatrixWorld(true)
  const frameInverse = options.frame === 'world' ? new Matrix4() : new Matrix4().getInverse(object3d.matrixWorld)
  const exclude = options.exclude === undefined ? /faceCage/i : options.exclude
  const excluded = bone => !!(exclude && bone && bone.name && exclude.test(bone.name))
  // excluded bones hand their role over to the nearest ancestor that is kept
  const ancestorCache = new Map()
  const keptAncestor = bone => {
    if (!bone) return null
    if (!ancestorCache.has(bone)) {
      let x = bone
      while (x && x.isBone && excluded(x)) x = x.parent
      ancestorCache.set(bone, x && x.isBone ? x : null)
    }
    return ancestorCache.get(bone)
  }
  const variants = options.pose === 'bind' ? ['bind'] : options.pose === 'current' ? ['current'] : ['bind', 'current']

  const skeletons = []
  const skeletonNames = new Map()
  object3d.traverse(o => {
    if (o.skeleton && o.skeleton.bones && !skeletons.includes(o.skeleton)) {
      skeletons.push(o.skeleton)
      // name after the container the site puts skinned meshes in ("Skeleton human", ...)
      const holder = o.skeleton.obj || o.parent
      skeletonNames.set(o.skeleton, holder && holder.name ? holder.name.replace(/^Skeleton\s*/i, '') : '')
    }
  })

  // bones that actually move geometry, per skeleton
  const deformBones = new Map(skeletons.map(sk => [sk, new Set()]))
  const skeletonBones = new Map(skeletons.map(sk => [sk, new Set(sk.bones.filter(Boolean))]))
  const markIndices = (sk, indexArray, weightArray, pairs) => {
    const set = deformBones.get(sk)
    for (let i = 0; i < indexArray.length; i += pairs ? 2 : 1) {
      const w = pairs ? indexArray[i + 1] : weightArray[i]
      const bone = keptAncestor(sk.bones[indexArray[i]])
      if (w !== 0 && bone && skeletonBones.get(sk).has(bone)) set.add(bone)
    }
  }
  object3d.traverseVisible(o => {
    if (!o.isMesh) return
    const g = o.geometry
    if (o.skeleton && deformBones.has(o.skeleton) && g && g.attributes) {
      if (Array.isArray(g.skinNames) && g.skinNames.length) {
        // (index, weight) pairs packed in vec4s; only "is the weight non-zero" is used
        for (const n of g.skinNames) if (g.attributes[n]) markIndices(o.skeleton, g.attributes[n].array, null, true)
      } else if (Array.isArray(g.skinIndexNames)) {
        g.skinIndexNames.forEach((n, k) => {
          const ia = g.attributes[n]
          const wa = g.attributes[g.skinWeightNames[k]]
          if (ia && wa) markIndices(o.skeleton, ia.array, wa.array, false)
        })
      } else if (g.attributes.skinIndex && g.attributes.skinWeight) {
        markIndices(o.skeleton, g.attributes.skinIndex.array, g.attributes.skinWeight.array, false)
      }
    } else if (!o.isSkinnedMesh) {
      // rigid part: the bone it hangs on deforms it
      let b = o.parent
      while (b && !b.isBone) b = b.parent
      b = keptAncestor(b)
      if (b) for (const [sk, set] of deformBones) if (skeletonBones.get(sk).has(b)) set.add(b)
    }
  })

  // 'deform' mode: deform bones plus the joints that connect them. Starting from deform bones and all
  // their ancestors, drop every non-deform bone with at most one kept child (pure helper chains);
  // what remains besides deform bones are the branching joints (spine, shoulders, elbows, fingers...)
  const keptBones = new Map()
  for (const sk of skeletons) {
    const deform = deformBones.get(sk)
    const inSkel = new Set(sk.bones.filter(Boolean))
    const keep = new Set()
    for (const b of deform) {
      let x = b
      while (x && x.isBone && inSkel.has(x) && !keep.has(x)) { keep.add(x); x = x.parent }
    }
    const keptParent = b => {
      let x = b.parent
      while (x) { if (keep.has(x)) return x; x = x.parent }
      return null
    }
    let changed = true
    while (changed) {
      changed = false
      const kids = new Map()
      keep.forEach(b => { const p = keptParent(b); if (p) kids.set(p, (kids.get(p) || 0) + 1) })
      for (const b of [...keep]) {
        if (!deform.has(b) && (kids.get(b) || 0) <= 1) { keep.delete(b); changed = true }
      }
    }
    keptBones.set(sk, keep)
  }

  const scene = new Scene()
  scene.name = 'Armatures'
  const usedNames = new Set()
  const unique = (base, used = usedNames) => {
    let n = base
    let c = 1
    while (used.has(n)) n = `${base}_${c++}`
    used.add(n)
    return n
  }

  const p = new Vector3()
  const q = new Quaternion()
  const s = new Vector3()
  const one = new Vector3(1, 1, 1)

  const addArmature = (skeleton, si, variant) => {
    // world matrix of every bone (bind or on-screen pose), scale removed (Blender rest bones carry no scale)
    const rest = new Map()
    // the removed scale, when it isn't 1: e.g. a companion mirrored onto the other side has a negative scale
    const scales = new Map()
    skeleton.bones.forEach((bone, i) => {
      if (!bone || !skeleton.boneInverses[i] || rest.has(bone)) return
      if (excluded(bone)) return
      if (boneMode === 'useful' && bone.isUseful === false) return
      if (boneMode === 'deform' && !keptBones.get(skeleton).has(bone)) return
      const world = variant === 'bind'
        ? new Matrix4().getInverse(skeleton.boneInverses[i])
        : frameInverse.clone().multiply(bone.matrixWorld)
      safeDecompose(world, p, q, s)
      rest.set(bone, new Matrix4().compose(p.multiplyScalar(scale), q, one))
      if (s.toArray().some(v => Math.abs(v - 1) > 1e-4)) scales.set(bone, s.toArray().map(v => Math.round(v * 1e5) / 1e5))
    })
    if (!rest.size) return

    const group = new Group()
    const suffix = variants.length > 1 ? (variant === 'bind' ? '_TPose' : '_Pose') : ''
    group.name = unique(cleanName(skeletonNames.get(skeleton), `Armature_${si}`) + suffix)
    scene.add(group)

    // bone names are unique per armature, so both pose variants share the same names
    const boneNames = new Set()
    const newBones = new Map()
    for (const src of rest.keys()) {
      const b = new Bone()
      b.name = unique(cleanName(src.name, `bone_${newBones.size}`), boneNames)
      // exported as glTF extras; tools/blender_rig_stl.py uses it to set use_deform
      b.userData.deform = deformBones.get(skeleton).has(src)
      // the addon's pose step puts it back (a negative value mirrors the bone)
      if (scales.has(src)) b.userData.herosaver_scale = scales.get(src)
      newBones.set(src, b)
    }

    // nearest exported ancestor (skips filtered/foreign bones)
    const exportedParent = bone => {
      let o = bone.parent
      while (o) {
        if (rest.has(o)) return o
        o = o.parent
      }
      return null
    }

    for (const [src, b] of newBones) {
      const parent = exportedParent(src)
      const local = parent ? new Matrix4().getInverse(rest.get(parent)).multiply(rest.get(src)) : rest.get(src).clone()
      safeDecompose(local, b.position, b.quaternion, b.scale)
      if (parent) newBones.get(parent).add(b)
      else group.add(b)
    }

    // placeholder skin so the importer creates a real armature; delete it in Blender if you like
    const bones = [...newBones.values()]
    const geometry = new BufferGeometry()
    geometry.setAttribute('position', new BufferAttribute(new Float32Array(9), 3))
    geometry.setAttribute('skinIndex', new BufferAttribute(new Uint16Array(12), 4))
    geometry.setAttribute('skinWeight', new BufferAttribute(new Float32Array([1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0]), 4))
    const helper = new SkinnedMesh(geometry, new MeshBasicMaterial())
    helper.name = `${group.name}_placeholder`
    const inverses = [...rest.values()].map(m => new Matrix4().getInverse(m))
    helper.bind(new Skeleton(bones, inverses), new Matrix4())
    group.add(helper)
  }

  skeletons.forEach((skeleton, si) => variants.forEach(variant => addArmature(skeleton, si, variant)))

  return scene
}
