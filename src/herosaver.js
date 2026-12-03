/* global Blob */

import { STLExporter } from 'three/examples/jsm/exporters/STLExporter.js'
import { OBJExporter } from 'three/examples/jsm/exporters/OBJExporter.js'
import { GLTFExporter } from 'three/examples/jsm/exporters/GLTFExporter.js'
import { saveAs } from 'file-saver'
import { character, getName, process } from './utils'
import { buildRig } from './rig'
import { buildArmatures } from './armature'
import { sanitizeExport } from './safe'

// export full scene as JSON (for debugging)
// you can use this to load it later: https://threejs.org/docs/#api/en/loaders/ObjectLoader
window.saveJson = () => saveAs(new Blob([JSON.stringify(window.CK.data.getJson())], { type: 'application/json;charset=utf-8' }), `${getName()}.json`)

// export character as STL file
window.saveStl = subdivisions => {
  const group = process(character, subdivisions, !!character.data.mirroredPose)
  const exporter = new STLExporter()
  saveAs(new Blob([exporter.parse(group)], { type: 'application/sla;charset=utf-8' }), `${getName()}.stl`)
}

// export character as OBJ file
window.saveObj = subdivisions => {
  const group = process(character, subdivisions, !!character.data.mirroredPose)
  const exporter = new OBJExporter()
  saveAs(new Blob([exporter.parse(group)], { type: 'application/octet-stream;charset=utf-8' }), `${getName()}.obj`)
}

// export character with armature (skeleton) + skin weights as glTF, for Blender & co.
// options: { pose: 'bind' | 'current', scale: 1, binary: true, armatures: true }
// armatures: also include every skeleton as a separate armature in T-pose and in the on-screen pose
const exportRig = (options = {}) => new Promise(resolve => {
  const { scene, animations } = buildRig(character, { mirroredPose: !!character.data.mirroredPose, ...options })
  if (options.armatures !== false) {
    const extra = buildArmatures(character, { scale: options.scale, bones: options.bones, usefulOnly: options.usefulOnly, frame: options.frame, exclude: options.exclude, pose: 'both' })
    for (const child of [...extra.children]) scene.add(child)
  }
  // the extra armatures already carry the on-screen pose; a "Pose" action would be applied by
  // Blender on import and move rigid parts out of the T-pose, so it is opt-in then
  const clips = options.armatures !== false && !options.poseAction ? [] : animations
  sanitizeExport(scene, clips)
  const binary = options.binary !== false
  new GLTFExporter().parse(scene, result => {
    if (binary) {
      saveAs(new Blob([result], { type: 'model/gltf-binary' }), `${getName()}.glb`)
    } else {
      saveAs(new Blob([JSON.stringify(result)], { type: 'model/gltf+json;charset=utf-8' }), `${getName()}.gltf`)
    }
    resolve()
  }, { binary, animations: clips, onlyVisible: false })
})

// export rigged character as GLB file
window.saveGlb = options => exportRig({ ...options, binary: true })

// export rigged character as glTF (JSON, embedded buffers)
window.saveGltf = options => exportRig({ ...options, binary: false })

// export only the skeleton(s) as GLB: each skeleton in T-pose and in the on-screen pose
// options: { pose: 'both' | 'bind' | 'current', bones: 'deform' | 'useful' | 'all', frame: 'character' | 'world', scale: 1 }
window.saveArmature = (options = {}) => new Promise(resolve => {
  const scene = buildArmatures(character, options)
  sanitizeExport(scene)
  new GLTFExporter().parse(scene, result => {
    saveAs(new Blob([result], { type: 'model/gltf-binary' }), `${getName()}_armature.glb`)
    resolve()
  }, { binary: true, onlyVisible: false })
})

// building blocks, e.g. for debugging in the console
window.herosaver = { buildRig, buildArmatures, sanitizeExport }
