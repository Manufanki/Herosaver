// Build a rigged copy of a character: SkinnedMeshes + one shared armature + skin weights.
// The result can be exported with GLTFExporter (GLB/glTF) and imported in Blender.

import {
  AnimationClip,
  Bone,
  BufferAttribute,
  BufferGeometry,
  Group,
  Matrix4,
  Mesh,
  MeshStandardMaterial,
  Quaternion,
  QuaternionKeyframeTrack,
  Scene,
  Skeleton,
  SkinnedMesh,
  Vector3,
  VectorKeyframeTrack
} from 'three'
import { safeDecompose } from './safe'

// list of [indexAttributeName, weightAttributeName] for a geometry
const getSkinAttributeNames = geometry => {
  // the site stores more than 4 influences per vertex in several attribute-pairs
  if (Array.isArray(geometry.skinIndexNames) && geometry.skinIndexNames.length) {
    return geometry.skinIndexNames.map((n, i) => [n, geometry.skinWeightNames[i]])
  }
  if (geometry.attributes.skinIndex && geometry.attributes.skinWeight) {
    return [['skinIndex', 'skinWeight']]
  }
  return []
}

// position of vertex i with active morph targets applied (same logic as the STL export)
const morphedPosition = (mesh, geometry, i, target) => {
  const position = geometry.attributes.position
  target.set(position.getX(i), position.getY(i), position.getZ(i))

  // site-specific: influences stored on the geometry, morphs are deltas
  if (geometry.morphTargetInfluences !== undefined && geometry.morphAttributes.position) {
    for (let mt = 0; mt < geometry.morphAttributes.position.length; mt++) {
      const influence = geometry.morphTargetInfluences[mt]
      if (!influence) continue
      if (geometry.morphTargetDictionary && geometry.morphTargetDictionary.hide === mt) continue
      const morph = geometry.morphAttributes.position[mt]
      target.x += morph.getX(i) * influence
      target.y += morph.getY(i) * influence
      target.z += morph.getZ(i) * influence
    }
  } else if (mesh.morphTargetInfluences !== undefined && geometry.morphAttributes.position) {
    // plain three.js morph targets
    const bx = target.x
    const by = target.y
    const bz = target.z
    for (let mt = 0; mt < geometry.morphAttributes.position.length; mt++) {
      const influence = mesh.morphTargetInfluences[mt]
      if (!influence) continue
      const morph = geometry.morphAttributes.position[mt]
      const relative = !!geometry.morphTargetsRelative
      target.x += (morph.getX(i) - (relative ? 0 : bx)) * influence
      target.y += (morph.getY(i) - (relative ? 0 : by)) * influence
      target.z += (morph.getZ(i) - (relative ? 0 : bz)) * influence
    }
  }
  return target
}

const flipWinding = geometry => {
  if (geometry.index) {
    const index = geometry.index.array
    for (let i = 0; i < index.length; i += 3) {
      const t = index[i]
      index[i] = index[i + 2]
      index[i + 2] = t
    }
    return
  }
  for (const name of Object.keys(geometry.attributes)) {
    const attr = geometry.attributes[name]
    const size = attr.itemSize
    const a = attr.array
    for (let tri = 0; tri < attr.count; tri += 3) {
      for (let k = 0; k < size; k++) {
        const t = a[tri * size + k]
        a[tri * size + k] = a[(tri + 2) * size + k]
        a[(tri + 2) * size + k] = t
      }
    }
  }
}

const findAncestorBone = object => {
  let o = object.parent
  while (o) {
    if (o.isBone) return o
    o = o.parent
  }
  return null
}

/**
 * Build a scene with one armature (all bones used by the character) and a SkinnedMesh per visible mesh.
 *
 * options:
 *   pose: 'bind' (default) - armature rest pose = the model's bind pose (clean rig to re-pose),
 *                            the current on-screen pose is added as an animation ("Pose").
 *         'current'        - mesh and rest pose are exactly what you see on screen.
 *   scale: uniform scale factor for the whole export (default 1)
 *   mirroredPose: flip triangle winding (used by the site when the pose is mirrored)
 *   frame: 'character' (default) - on-screen placement relative to the exported object
 *                                  (removes turntable rotation/offsets above it)
 *          'world'               - raw world placement
 *   rig: true  - always add the merged armature ("Armature") and bind the meshes to it
 *        false - plain meshes only (bind-pose placement), no merged armature
 *        default: only when at least one mesh has readable skin weights
 *
 * every exported mesh gets glTF extras (custom properties in Blender):
 *   herosaver_group    - 'human', an animal name ('canine', 'hawk', ...), 'items' or 'baseplate'
 *   herosaver_skeleton - name of the skeleton the part belongs to
 *   herosaver_bone     - for rigid parts: the bone it hangs on, then its ancestors, joined by '|'
 *
 * returns { scene, animations }
 */
export const buildRig = (object3d, options = {}) => {
  const pose = options.pose === 'current' ? 'current' : 'bind'
  const scale = options.scale || 1
  const mirroredPose = !!options.mirroredPose

  object3d.updateMatrixWorld(true)

  // on-screen (current) world matrices are taken relative to this frame
  const frameInverse = options.frame === 'world' ? new Matrix4() : new Matrix4().getInverse(object3d.matrixWorld)
  const cw = obj => frameInverse.clone().multiply(obj.matrixWorld)

  // bind pose of every bone of every skeleton in the scene (also skeletons whose weights we can't read)
  const globalBind = new Map()
  const skeletonName = new Map() // skeleton -> name ("Skeleton human" -> "human")
  const boneSkeleton = new Map() // bone -> skeleton name
  object3d.traverse(o => {
    if (!o.skeleton || !o.skeleton.bones) return
    if (!skeletonName.has(o.skeleton)) {
      const holder = o.skeleton.obj || o.parent
      const name = holder && holder.name ? holder.name.replace(/^Skeleton\s*/i, '') : ''
      skeletonName.set(o.skeleton, name)
      o.skeleton.bones.forEach(b => { if (b && !boneSkeleton.has(b)) boneSkeleton.set(b, name) })
    }
    o.skeleton.bones.forEach((bone, i) => {
      const inv = o.skeleton.boneInverses && o.skeleton.boneInverses[i]
      if (bone && inv && !globalBind.has(bone)) globalBind.set(bone, new Matrix4().getInverse(inv))
    })
  })

  // conjugate a world matrix with the uniform export-scale (scales translation, keeps rotation)
  const S = new Matrix4().makeScale(scale, scale, scale)
  const Sinv = new Matrix4().makeScale(1 / scale, 1 / scale, 1 / scale)
  const scaled = m => new Matrix4().multiplyMatrices(S, m).multiply(Sinv)

  const meshes = []
  object3d.traverseVisible(o => { if (o.isMesh) meshes.push(o) })
  const keepRig = options.rig !== undefined
    ? !!options.rig
    : meshes.some(m => m.skeleton && m.geometry && m.geometry.attributes && getSkinAttributeNames(m.geometry).length)

  // which character a part belongs to, from the scene structure only
  const skeletonOfObject = obj => {
    if (obj.skeleton && skeletonName.has(obj.skeleton)) return skeletonName.get(obj.skeleton)
    let o = obj.parent
    while (o) {
      if (o.isBone && boneSkeleton.has(o)) return boneSkeleton.get(o)
      if (o.skeleton && skeletonName.has(o.skeleton)) return skeletonName.get(o.skeleton)
      o = o.parent
    }
    return ''
  }
  const partGroup = (name, skel) => {
    if (/^base/i.test(name)) return 'baseplate'
    if (/item/i.test(name)) return 'items'
    return skel || 'other'
  }
  const cleanName = n => n.replace(/[[\]./:\s]/g, '_')
  const meshNames = new Set()
  const meshName = (mesh, mi) => {
    // unnamed sub-parts (e.g. under bodyUpper) are named after their parent part
    let base = mesh.name
    if (!base && mesh.parent && mesh.parent.isMesh && mesh.parent.name) base = `${mesh.parent.name}_part`
    base = cleanName(base || `mesh_${mi}`)
    let n = base
    let c = 1
    while (meshNames.has(n)) n = `${base}_${c++}`
    meshNames.add(n)
    return n
  }

  // collect every source bone + its bind world matrix (from the inverse bind matrices)
  const bindWorld = new Map() // sourceBone -> Matrix4
  const addBone = bone => {
    if (bindWorld.has(bone)) return
    bindWorld.set(bone, null)
    // keep the hierarchy complete up to the top-most bone
    if (bone.parent && bone.parent.isBone) addBone(bone.parent)
  }
  for (const mesh of meshes) {
    if (mesh.skeleton && getSkinAttributeNames(mesh.geometry).length) {
      mesh.skeleton.bones.forEach((bone, i) => {
        addBone(bone)
        if (!bindWorld.get(bone) && mesh.skeleton.boneInverses[i]) {
          bindWorld.set(bone, new Matrix4().getInverse(mesh.skeleton.boneInverses[i]))
        }
      })
    } else {
      const bone = findAncestorBone(mesh)
      if (bone) addBone(bone)
    }
  }

  const sourceBones = [...bindWorld.keys()]
  for (const bone of sourceBones) {
    if (!bindWorld.get(bone) && globalBind.has(bone)) bindWorld.set(bone, globalBind.get(bone))
  }

  // world matrix of each exported bone in the exported rest pose
  const restWorld = new Map()
  const hasBind = b => !!(bindWorld.get(b) || globalBind.get(b))
  const rest = b => (bindWorld.has(b) ? resolveRest(b) : globalBind.get(b))
  const boundAncestor = bone => {
    let o = bone.parent
    while (o) {
      if (o.isBone && (hasBind(o) || bindWorld.has(o))) return o
      o = o.parent
    }
    return null
  }
  let boundPositions = null
  const nearestBound = bone => {
    if (!boundPositions) {
      boundPositions = [...globalBind.keys()].map(b => [b, new Vector3().setFromMatrixPosition(cw(b))])
    }
    const pos = new Vector3().setFromMatrixPosition(cw(bone))
    let best = null
    let bestD = Infinity
    for (const [b, bp] of boundPositions) {
      const d = bp.distanceToSquared(pos)
      if (d < bestD) { bestD = d; best = b }
    }
    return best
  }
  const resolveRest = bone => {
    if (restWorld.has(bone)) return restWorld.get(bone)
    let m
    if (pose === 'current') {
      m = cw(bone)
    } else if (bindWorld.get(bone)) {
      m = bindWorld.get(bone).clone()
    } else {
      // bone without inverse bind matrix: keep its current offset to the nearest bound ancestor
      // (also through plain Object3Ds), or, for parts glued onto a surface, to the nearest bound bone
      const anchor = boundAncestor(bone) || nearestBound(bone)
      if (anchor) {
        const anchorRest = rest(anchor)
        m = anchorRest.clone().multiply(new Matrix4().getInverse(cw(anchor))).multiply(cw(bone))
      } else {
        m = cw(bone)
      }
    }
    restWorld.set(bone, m)
    return m
  }
  sourceBones.forEach(resolveRest)

  // Blender bones cannot store scale in their rest pose, so the exported rest matrices are
  // scale-free. The inverse bind matrices compensate, so the skinning stays exact.
  const exportRest = new Map()
  const p = new Vector3()
  const q = new Quaternion()
  const s = new Vector3()
  const one = new Vector3(1, 1, 1)
  for (const bone of sourceBones) {
    safeDecompose(restWorld.get(bone), p, q, s)
    exportRest.set(bone, new Matrix4().compose(p, q, one))
  }

  // create the new bones
  const scene = new Scene()
  scene.name = 'Hero'
  const armature = new Group()
  armature.name = 'Armature'
  if (keepRig) scene.add(armature)

  const usedNames = new Set()
  const uniqueName = (name, fallback) => {
    const base = (name || fallback).replace(/[[\]./:\s]/g, '_')
    let n = base
    let c = 1
    while (usedNames.has(n)) n = `${base}_${c++}`
    usedNames.add(n)
    return n
  }

  const newBones = new Map() // sourceBone -> Bone
  sourceBones.forEach((src, i) => {
    const b = new Bone()
    b.name = uniqueName(src.name, `bone_${i}`)
    newBones.set(src, b)
  })

  const decomposeLocal = (worldMatrix, parentWorldMatrix, target) => {
    const local = parentWorldMatrix
      ? new Matrix4().getInverse(parentWorldMatrix).multiply(worldMatrix)
      : worldMatrix.clone()
    safeDecompose(local, target.position, target.quaternion, target.scale)
  }

  for (const src of sourceBones) {
    const b = newBones.get(src)
    const parentSrc = src.parent && src.parent.isBone ? src.parent : null
    const world = scaled(exportRest.get(src))
    decomposeLocal(world, parentSrc ? scaled(exportRest.get(parentSrc)) : null, b)
    if (parentSrc) newBones.get(parentSrc).add(b)
    else armature.add(b)
  }

  const allNewBones = sourceBones.map(src => newBones.get(src))
  const jointIndex = new Map(sourceBones.map((src, i) => [src, i]))
  const boneInverses = sourceBones.map(src => new Matrix4().getInverse(scaled(exportRest.get(src))))
  const skeleton = new Skeleton(allNewBones, boneInverses)

  const material = new MeshStandardMaterial({ color: 0xcccccc, roughness: 0.8 })
  const v = new Vector3()
  const tmp = new Vector3()
  const acc = new Vector3()

  meshes.forEach((mesh, mi) => {
    const geometry = mesh.geometry
    if (!geometry || !geometry.isBufferGeometry || !geometry.attributes.position) {
      console.warn('Geometry type unsupported', geometry)
      return
    }

    const count = geometry.attributes.position.count
    const skinNames = mesh.skeleton ? getSkinAttributeNames(geometry) : []
    const rigidBone = skinNames.length ? null : findAncestorBone(mesh)

    const positions = new Float32Array(count * 3)
    let influences = [] // per vertex: array of [joint, weight]

    if (skinNames.length) {
      const srcBones = mesh.skeleton.bones
      const srcInverses = mesh.skeleton.boneInverses
      const boneCurrent = new Map()
      const current = bone => {
        if (!boneCurrent.has(bone)) boneCurrent.set(bone, cw(bone))
        return boneCurrent.get(bone)
      }
      for (let i = 0; i < count; i++) {
        morphedPosition(mesh, geometry, i, v)
        const weights = new Map()
        acc.set(0, 0, 0)
        for (const [indexName, weightName] of skinNames) {
          const ia = geometry.getAttribute(indexName)
          const wa = geometry.getAttribute(weightName)
          if (!ia || !wa) continue
          for (let k = 0; k < ia.itemSize; k++) {
            const w = k === 0 ? wa.getX(i) : k === 1 ? wa.getY(i) : k === 2 ? wa.getZ(i) : wa.getW(i)
            if (!w) continue
            const si = k === 0 ? ia.getX(i) : k === 1 ? ia.getY(i) : k === 2 ? ia.getZ(i) : ia.getW(i)
            const bone = srcBones[si]
            if (!bone) continue
            const j = jointIndex.get(bone)
            weights.set(j, (weights.get(j) || 0) + w)
            if (pose === 'current') {
              // same skinning as the STL export: bind space -> bone space -> current world
              tmp.copy(v).applyMatrix4(srcInverses[si]).applyMatrix4(current(bone)).multiplyScalar(w)
              acc.add(tmp)
            }
          }
        }
        if (pose === 'current') v.copy(acc)
        v.multiplyScalar(scale)
        positions.set([v.x, v.y, v.z], i * 3)
        influences.push([...weights.entries()])
      }
    } else {
      // unskinned mesh: bake its placement, attach rigidly to an ancestor bone if any
      let toRest
      if (mesh.isSkinnedMesh && mesh.skeleton) {
        // skinned on the site, but its weights are not readable: geometry is in bind space
        // (lines up with the bind-pose armatures), it can't follow the on-screen pose
        toRest = new Matrix4()
        console.warn('Herosaver: skin weights of', mesh.name, 'not readable, exported unskinned in bind pose')
      } else {
        toRest = cw(mesh)
        if (rigidBone && pose !== 'current') {
          // move from the bone's current placement into its rest placement
          toRest.premultiply(new Matrix4().getInverse(cw(rigidBone))).premultiply(restWorld.get(rigidBone))
        }
      }
      for (let i = 0; i < count; i++) {
        morphedPosition(mesh, geometry, i, v).applyMatrix4(toRest).multiplyScalar(scale)
        positions.set([v.x, v.y, v.z], i * 3)
      }
      if (rigidBone) influences = new Array(count).fill([[jointIndex.get(rigidBone), 1]])
    }

    const newGeometry = new BufferGeometry()
    newGeometry.setAttribute('position', new BufferAttribute(positions, 3))
    if (geometry.attributes.uv) newGeometry.setAttribute('uv', geometry.attributes.uv.clone())
    if (geometry.index) newGeometry.setIndex(geometry.index.clone())

    if (mirroredPose && pose === 'current') flipWinding(newGeometry)

    let newMesh
    if (influences.length && keepRig) {
      // keep all influences (sorted by weight), in sets of 4: JOINTS_0/WEIGHTS_0, JOINTS_1/WEIGHTS_1, ...
      let maxInfluences = 1
      influences = influences.map(list => {
        const sorted = list.filter(([, w]) => w > 0).sort((a, b) => b[1] - a[1])
        const total = sorted.reduce((s, [, w]) => s + w, 0)
        maxInfluences = Math.max(maxInfluences, sorted.length)
        return total > 0 ? sorted.map(([j, w]) => [j, w / total]) : sorted
      })
      const sets = Math.ceil(maxInfluences / 4)
      for (let s = 0; s < sets; s++) {
        const joints = new Uint16Array(count * 4)
        const weights = new Float32Array(count * 4)
        for (let i = 0; i < count; i++) {
          for (let k = 0; k < 4; k++) {
            const inf = influences[i][s * 4 + k]
            if (!inf) continue
            joints[i * 4 + k] = inf[0]
            weights[i * 4 + k] = inf[1]
          }
        }
        // GLTFExporter maps skinIndex/skinWeight to JOINTS_0/WEIGHTS_0 and joints_n -> JOINTS_n
        newGeometry.setAttribute(s === 0 ? 'skinIndex' : `joints_${s}`, new BufferAttribute(joints, 4))
        newGeometry.setAttribute(s === 0 ? 'skinWeight' : `weights_${s}`, new BufferAttribute(weights, 4))
      }
      newGeometry.computeVertexNormals()
      newMesh = new SkinnedMesh(newGeometry, material)
      newMesh.bind(skeleton, new Matrix4())
    } else {
      newGeometry.computeVertexNormals()
      newMesh = new Mesh(newGeometry, material)
    }
    newMesh.name = meshName(mesh, mi)
    const skel = skeletonOfObject(mesh)
    const label = mesh.name || (mesh.parent && mesh.parent.isMesh ? mesh.parent.name : '') || ''
    newMesh.userData.herosaver_group = partGroup(label, skel)
    newMesh.userData.herosaver_skeleton = skel
    if (rigidBone && !(mesh.isSkinnedMesh && mesh.skeleton)) {
      // the bone it hangs on, then its ancestors (the armatures may leave out some bones)
      const chain = []
      for (let o = rigidBone; o && chain.length < 16; o = o.parent) if (o.isBone && o.name) chain.push(cleanName(o.name))
      newMesh.userData.herosaver_bone = chain.join('|')
    }
    scene.add(newMesh)
  })

  // in bind mode, store the on-screen pose as a one-frame animation so it is not lost
  const animations = []
  if (pose === 'bind' && keepRig) {
    // pose world matrix that deforms the exported mesh like the site does: current * bind^-1 * exportRest
    const poseWorld = new Map(sourceBones.map(src => [src, scaled(
      cw(src)
        .multiply(new Matrix4().getInverse(restWorld.get(src)))
        .multiply(exportRest.get(src))
    )]))
    const tracks = []
    for (const src of sourceBones) {
      const b = newBones.get(src)
      const parentSrc = src.parent && src.parent.isBone ? src.parent : null
      const world = poseWorld.get(src)
      const local = parentSrc ? new Matrix4().getInverse(poseWorld.get(parentSrc)).multiply(world) : world
      safeDecompose(local, p, q, s)
      tracks.push(new VectorKeyframeTrack(`${b.name}.position`, [0], [p.x, p.y, p.z]))
      tracks.push(new QuaternionKeyframeTrack(`${b.name}.quaternion`, [0], [q.x, q.y, q.z, q.w]))
      tracks.push(new VectorKeyframeTrack(`${b.name}.scale`, [0], [s.x, s.y, s.z]))
    }
    if (tracks.length) animations.push(new AnimationClip('Pose', -1, tracks))
  }

  return { scene, animations }
}
