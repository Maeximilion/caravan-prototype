"""Generate the G02 synthetic route and geometry-load maps in Unreal Editor."""

import unreal

DIRECTORY = "/Game/ReferenceBenchmark"
START = unreal.Vector(-1000, 0, 180)
FACING = unreal.Rotator(0, 0, 0)
ACTORS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
CUBE = unreal.load_asset("/Engine/BasicShapes/Cube.Cube")


def spawn(actor_class, name, position, rotation=FACING):
    actor = ACTORS.spawn_actor_from_class(actor_class, position, rotation)
    if not actor:
        raise RuntimeError(f"Could not spawn {name}")
    actor.set_actor_label(name)
    return actor


def box(name, x, y, z, width, depth, height):
    actor = spawn(unreal.StaticMeshActor, name, unreal.Vector(x, y, z))
    component = actor.get_editor_property("static_mesh_component")
    if not component.set_static_mesh(CUBE):
        raise RuntimeError(f"Could not assign a test mesh to {name}")
    actor.set_actor_scale3d(unreal.Vector(width / 100, depth / 100, height / 100))


def build_map(name, dense):
    world = unreal.EditorLoadingAndSavingUtils.new_blank_map(False)
    if not world:
        raise RuntimeError("Could not create a blank map")
    spawn(unreal.PlayerStart, "RouteStart", START)
    sun = spawn(unreal.DirectionalLight, "ReferenceSun", unreal.Vector(0, 0, 500),
                unreal.Rotator(pitch=-42, yaw=-23, roll=0))
    sun.get_editor_property("light_component").set_mobility(unreal.ComponentMobility.MOVABLE)

    # Coordinates are centimetres. The straight corridor follows +X.
    box("Ground", 1300, 0, -25, 4900, 2300, 50)
    for index in range(10):
        x = -640 + index * 380
        for sign in (-1, 1):
            box(f"RoutePost{index:02d}_{sign}", x, sign * 300, 85, 70, 70, 170)
    box("RouteEnd", 3040, 0, 220, 100, 440, 440)

    if dense:
        for index in range(12):
            for column in range(10):
                height = 80 + (index + column) % 4 * 50
                y = (-1 if column < 5 else 1) * (410 + column % 5 * 110)
                box(f"Load{index:02d}_{column:02d}", -550 + index * 300, y,
                    height / 2, 70, 70, height)

    if not unreal.EditorLoadingAndSavingUtils.save_map(world, f"{DIRECTORY}/{name}"):
        raise RuntimeError(f"Could not save {name}")
    unreal.log(f"ROJ_REFERENCE_AUTHORED {name} boxes={142 if dense else 22} "
               f"start={START} facing={FACING}")


if CUBE is None:
    raise RuntimeError("The engine test cube is missing")
build_map("QuietRoute", dense=False)
build_map("DenseRoute", dense=True)
