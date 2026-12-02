"""Deterministic 1-Click FX Starters for HoudiPal (Houdini 20.5 - 22.0+)."""

FX_STARTERS = [
    ("pyro", "Pyro Smoke / Fire", "Sparse Pyro solver wired to VDB output"),
    ("rbd", "RBD Destruction", "Material Fracture + Bullet Solver"),
    ("vellum", "Vellum Cloth", "Vellum Constraints (Cloth) + Vellum Solver"),
    ("vdb_remesh", "VDB Procedural Remesh", "VDB from Polygons + Smooth SDF + Convert VDB"),
]


def _set_parm(node, name, value):
    """Safely set a parameter on a Houdini node if it exists."""
    parm = node.parm(name)
    if parm is not None:
        parm.set(value)
        return True
    return False


def _create_unique_obj_geo(base_name):
    """Create a uniquely named /obj geo container."""
    import hou  # type: ignore

    obj = hou.node("/obj")
    return obj.createNode("geo", base_name, force_valid_node_name=True)


def _get_or_create_source_sop(geo, default_kind="sphere"):
    """Wire selected SOP/Geo via object_merge into `geo`, or create a clean procedural starter."""
    import hou  # type: ignore

    sel = hou.selectedNodes()
    source_sop = None
    for node in sel:
        if node.parent() == geo:
            continue
        cat = node.type().category().name()
        if cat == "Sop":
            source_sop = node
            break
        if cat == "Object":
            disp = node.displayNode()
            if disp is not None:
                source_sop = disp
                break

    if source_sop is not None:
        om = geo.createNode("object_merge", "IN_SELECTED_GEO")
        _set_parm(om, "objpath1", source_sop.path())
        _set_parm(om, "xformtype", 1)  # Into This Object
        return om, f"selected '{source_sop.path()}'"

    if default_kind == "box":
        src = geo.createNode("box", "source_box")
        _set_parm(src, "ty", 2.0)
        return src, "procedural box"

    if default_kind == "grid":
        src = geo.createNode("grid", "source_cloth_grid")
        _set_parm(src, "rows", 30)
        _set_parm(src, "cols", 30)
        _set_parm(src, "sizex", 4.0)
        _set_parm(src, "sizey", 4.0)
        _set_parm(src, "ty", 2.5)
        return src, "procedural cloth grid"

    if default_kind == "torus":
        torus = geo.createNode("torus", "source_torus")
        _set_parm(torus, "rows", 48)
        _set_parm(torus, "cols", 48)
        mtn = geo.createNode("mountain::2.0", "noise_displace")
        mtn.setInput(0, torus)
        _set_parm(mtn, "height", 0.25)
        return mtn, "procedural displaced torus"

    src = geo.createNode("sphere", "source_sphere")
    _set_parm(src, "type", 1)  # Polygon
    _set_parm(src, "radx", 0.7)
    _set_parm(src, "rady", 0.7)
    _set_parm(src, "radz", 0.7)
    return src, "procedural sphere"


def run_fx_starter(starter_id):
    """Build one of the 4 verified FX Starter networks inside a hou.undos.group().

    Returns:
        (ok: bool, message: str, created_geo_path: str)
    """
    import hou  # type: ignore

    sid = str(starter_id or "").lower().strip()
    label_map = {k: lbl for k, lbl, _ in FX_STARTERS}
    if sid not in label_map:
        return False, f"Unknown FX starter: {starter_id}", ""

    with hou.undos.group(f"HoudiPal FX Starter: {label_map[sid]}"):
        if sid == "pyro":
            geo = _create_unique_obj_geo("houdipal_pyro")
            src, src_desc = _get_or_create_source_sop(geo, "sphere")

            pyro_src = geo.createNode("pyrosource", "pyro_source")
            pyro_src.setInput(0, src)
            _set_parm(pyro_src, "mode", 1)  # Surface/Volume Scatter
            _set_parm(pyro_src, "particlesep", 0.08)

            rast = geo.createNode("volumerasterizeattributes", "rasterize_attrs")
            rast.setInput(0, pyro_src)
            _set_parm(rast, "attributes", "density temperature burn")
            _set_parm(rast, "voxelsize", 0.06)

            solver = geo.createNode("pyrosolver", "pyro_solver")
            solver.setInput(0, rast)

            out = geo.createNode("null", "OUT_PYRO_VDB")
            out.setInput(0, solver)
            out.setDisplayFlag(True)
            out.setRenderFlag(True)
            geo.layoutChildren()

            return True, f"Created Pyro Smoke / Fire setup in {geo.path()} (from {src_desc}).", geo.path()

        if sid == "rbd":
            geo = _create_unique_obj_geo("houdipal_rbd")
            src, src_desc = _get_or_create_source_sop(geo, "box")

            if src.name() == "IN_SELECTED_GEO":
                lift = geo.createNode("xform", "lift_for_drop")
                lift.setInput(0, src)
                _set_parm(lift, "ty", 2.5)
                frac_in = lift
            else:
                frac_in = src

            frac = geo.createNode("rbdmaterialfracture", "rbd_fracture")
            frac.setInput(0, frac_in)
            _set_parm(frac, "concrete_primarystrength", 150.0)
            _set_parm(frac, "concrete_chippingstrength", 75.0)

            solver = geo.createNode("rbdbulletsolver", "rbd_bullet_solver")
            solver.setInput(0, frac, 0)
            solver.setInput(1, frac, 1)
            solver.setInput(2, frac, 2)
            _set_parm(solver, "useground", 1)  # Ground Plane

            out = geo.createNode("null", "OUT_RBD")
            out.setInput(0, solver)
            out.setDisplayFlag(True)
            out.setRenderFlag(True)
            geo.layoutChildren()

            return True, f"Created RBD Destruction setup in {geo.path()} (from {src_desc}).", geo.path()

        if sid == "vellum":
            geo = _create_unique_obj_geo("houdipal_vellum")
            src, src_desc = _get_or_create_source_sop(geo, "grid")

            constraints = geo.createNode("vellumconstraints", "vellum_cloth")
            constraints.setInput(0, src)
            _set_parm(constraints, "constrainttype", "cloth")

            solver = geo.createNode("vellumsolver", "vellum_solver")
            solver.setInput(0, constraints, 0)
            solver.setInput(1, constraints, 1)
            solver.setInput(2, constraints, 2)
            _set_parm(solver, "useground", 1)  # Ground Plane

            out = geo.createNode("null", "OUT_VELLUM")
            out.setInput(0, solver)
            out.setDisplayFlag(True)
            out.setRenderFlag(True)
            geo.layoutChildren()

            return True, f"Created Vellum Cloth setup in {geo.path()} (from {src_desc}).", geo.path()

        if sid == "vdb_remesh":
            geo = _create_unique_obj_geo("houdipal_vdb_remesh")
            src, src_desc = _get_or_create_source_sop(geo, "torus")

            vdb_from = geo.createNode("vdbfrompolygons", "vdb_from_polygons")
            vdb_from.setInput(0, src)
            _set_parm(vdb_from, "voxelsize", 0.03)

            vdb_smooth = geo.createNode("vdbsmoothsdf", "vdb_smooth")
            vdb_smooth.setInput(0, vdb_from)
            _set_parm(vdb_smooth, "iterations", 2)

            convert = geo.createNode("convertvdb", "convert_to_poly")
            convert.setInput(0, vdb_smooth)
            _set_parm(convert, "conversion", "poly")

            out = geo.createNode("null", "OUT_VDB_REMESH")
            out.setInput(0, convert)
            out.setDisplayFlag(True)
            out.setRenderFlag(True)
            geo.layoutChildren()

            return True, f"Created VDB Procedural Remesh setup in {geo.path()} (from {src_desc}).", geo.path()

    return False, f"Unhandled starter: {starter_id}", ""
