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
 *   usefulOnly: skip helper bones the site marks as not useful (default false)
 *   frame: 'character' (default) - on-screen pose relative to the character (removes the site's turntable rotation/offset)
 *          'world'               - on-screen pose in the site's world space
 *   pose: 'both' (default) - every skeleton twice: "<name>_TPose" (bind pose) and "<name>_Pose" (on-screen pose)
 *         'bind'           - only the bind pose (T/A-pose)
 *         'current'        - only the on-screen pose
 *
 * returns a Scene with one Group per skeleton, each holding a bone tree and a tiny
 * placeholder SkinnedMesh (glTF importers only build an armature for a skin).
 */
export const buildArmatures = (object3d, options = {}) => {
  const scale = options.scale || 1
  const usefulOnly = !!options.usefulOnly
  object3d.updateMatrixWorld(true)
  const frameInverse = options.frame === 'world' ? new Matrix4() : new Matrix4().getInverse(object3d.matrixWorld)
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
    skeleton.bones.forEach((bone, i) => {
      if (!bone || !skeleton.boneInverses[i] || rest.has(bone)) return
      if (usefulOnly && bone.isUseful === false) return
      const world = variant === 'bind'
        ? new Matrix4().getInverse(skeleton.boneInverses[i])
        : frameInverse.clone().multiply(bone.matrixWorld)
      safeDecompose(world, p, q, s)
      rest.set(bone, new Matrix4().compose(p.multiplyScalar(scale), q, one))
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
