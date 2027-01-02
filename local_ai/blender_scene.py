"""Run only in a new, background Blender process with factory startup."""

import sys

import bpy


shape, target = sys.argv[-2:]
bpy.ops.wm.read_factory_settings(use_empty=True)
if shape == "구":
    bpy.ops.mesh.primitive_uv_sphere_add(segments=48, ring_count=24)
    bpy.ops.object.shade_smooth()
elif shape == "원기둥":
    bpy.ops.mesh.primitive_cylinder_add(vertices=48)
elif shape == "도넛":
    bpy.ops.mesh.primitive_torus_add(major_segments=64, minor_segments=24)
    bpy.ops.object.shade_smooth()
elif shape == "정육면체":
    bpy.ops.mesh.primitive_cube_add()
    bevel = bpy.context.object.modifiers.new("모서리", "BEVEL")
    bevel.width, bevel.segments = 0.08, 4
else:
    raise ValueError("Unknown shape")
obj = bpy.context.object
obj.name = shape
material = bpy.data.materials.new(name="수아 블루")
material.diffuse_color = (0.14, 0.22, 0.9, 1)
obj.data.materials.append(material)
bpy.ops.object.camera_add(location=(4, -5, 3))
camera = bpy.context.object
camera.rotation_euler = (-camera.location).to_track_quat("-Z", "Y").to_euler()
bpy.context.scene.camera = camera
bpy.ops.object.light_add(type="AREA", location=(2, -2, 4))
light = bpy.context.object
light.data.energy = 600
light.data.size = 4
light.rotation_euler = (-light.location).to_track_quat("-Z", "Y").to_euler()
bpy.ops.wm.save_as_mainfile(filepath=target)
