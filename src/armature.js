// Export only the skeleton(s) of a character, in their bind pose (usually T/A-pose).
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

const cleanName = (name, fallback) => (name || fallback).replace(/[[\]./:\s]/g, '_')

/**
 * options:
 *   scale: uniform scale (default 1)
 *   usefulOnly: skip helper bones the site marks as not useful (default false)
 *
 * returns a Scene with one Group per skeleton, each holding a bone tree and a tiny
 * placeholder SkinnedMesh (glTF importers only build an armature for a skin).
 */
export const buildArmatures = (object3d, options = {}) => {
  const scale = options.scale || 1
  const usefulOnly = !!options.usefulOnly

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
  const unique = base => {
    let n = base
    let c = 1
    while (usedNames.has(n)) n = `${base}_${c++}`
    usedNames.add(n)
    return n
  }

  const p = new Vector3()
  const q = new Quaternion()
  const s = new Vector3()
  const one = new Vector3(1, 1, 1)

  skeletons.forEach((skeleton, si) => {
    // bind-pose world matrix of every bone, scale removed (Blender rest bones carry no scale)
    const rest = new Map()
    skeleton.bones.forEach((bone, i) => {
      if (!bone || !skeleton.boneInverses[i] || rest.has(bone)) return
      if (usefulOnly && bone.isUseful === false) return
      const world = new Matrix4().getInverse(skeleton.boneInverses[i])
      world.decompose(p, q, s)
      rest.set(bone, new Matrix4().compose(p.multiplyScalar(scale), q, one))
    })
    if (!rest.size) return

    const group = new Group()
    group.name = unique(cleanName(skeletonNames.get(skeleton), `Armature_${si}`))
    scene.add(group)

    const newBones = new Map()
    for (const src of rest.keys()) {
      const b = new Bone()
      b.name = unique(cleanName(src.name, `bone_${newBones.size}`))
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
      local.decompose(b.position, b.quaternion, b.scale)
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
  })

  return scene
}
