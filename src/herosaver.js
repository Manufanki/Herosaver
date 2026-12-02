/* global Blob */

import { STLExporter } from 'three/examples/jsm/exporters/STLExporter.js'
import { OBJExporter } from 'three/examples/jsm/exporters/OBJExporter.js'
import { GLTFExporter } from 'three/examples/jsm/exporters/GLTFExporter.js'
import { saveAs } from 'file-saver'
import { character, getName, process } from './utils'
import { buildRig } from './rig'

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
// options: { pose: 'bind' | 'current', scale: 1, binary: true }
const exportRig = (options = {}) => new Promise(resolve => {
  const { scene, animations } = buildRig(character, { mirroredPose: !!character.data.mirroredPose, ...options })
  const binary = options.binary !== false
  new GLTFExporter().parse(scene, result => {
    if (binary) {
      saveAs(new Blob([result], { type: 'model/gltf-binary' }), `${getName()}.glb`)
    } else {
      saveAs(new Blob([JSON.stringify(result)], { type: 'model/gltf+json;charset=utf-8' }), `${getName()}.gltf`)
    }
    resolve()
  }, { binary, animations, onlyVisible: false })
})

// export rigged character as GLB file
window.saveGlb = options => exportRig({ ...options, binary: true })

// export rigged character as glTF (JSON, embedded buffers)
window.saveGltf = options => exportRig({ ...options, binary: false })
