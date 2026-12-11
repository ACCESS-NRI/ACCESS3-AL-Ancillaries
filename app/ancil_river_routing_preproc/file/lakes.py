# (C) Crown Copyright, Met Office. All rights reserved.
#
# This file is part of ancillary-file-science and is released under the
# BSD 3-Clause license.
# See LICENSE.txt in the root of the repository for full licensing details.

# Some of the content of this file has been produced with the assistance of
# Met Office Github Copilot

# This is a modified version of
# https://github.com/MetOffice/ancillary-file-science/blob/f8757900ef85ccaf79615c5202520a790a605859/Apps/LCT/lakes.py
# to support filling the Caspian Sea.

import itertools
import logging
import warnings

import ants
import cartopy.io.shapereader as shpreader
import numpy as np
from ants.utils.cube import extract_region_by_geometry
from shapely import contains_xy

_LOGGER = logging.getLogger(__name__)


def get_lake_geoms():
    """Get all lake geometries from Natural Earth.

    Shapefiles are sourced at 10m, 50m and 110m resolution, in that order.
    This means that if multiple resolutions exist for a particular lake, the highest
    resolution geometry will appear first in the returned iterable.

    Returns
    -------
    itertools.chain[cartopy.io.shapereader.Record]
        An iterable of records of lakes in the Natural Earth shapefiles.
    """

    def get_geom(res, name, category):
        filename = shpreader.natural_earth(resolution=res, name=name, category=category)
        lakes = shpreader.Reader(filename)
        records = lakes.records()
        return records

    # geom1 = get_geom("10m", "lakes", "physical")
    # geom2 = get_geom("50m", "lakes", "physical")
    # geom3 = get_geom("110m", "lakes", "physical")
    # For the Caspian need geography_marine_polys rather than lakes
    geom1 = get_geom("10m", "geography_marine_polys", "physical")
    geom2 = get_geom("50m", "geography_marine_polys", "physical")
    geom3 = get_geom("110m", "geography_marine_polys", "physical")
    return itertools.chain(geom1, geom2, geom3)


def get_lake_geom(name):
    """Get the geometry for a single named lake from Natural Earth.

    If multiple resolutions exist for a given lake, the highest resolution will be
    returned. Supported resolutions are 10m, 50m and 110m.

    Parameters
    ----------
    name: str
        Name of the lake to load a shapefile for. Case insensitive.

    Returns
    -------
    cartopy.io.shapereader.Record | None
        A single record of the named lake, loaded from the Natural Earth shapefiles.
        If no lake record exists in Natural Earth with the provided name, None will
        be returned, and a warning will be raised.
    """
    records = get_lake_geoms()
    res = None
    _LOGGER.info(f"Attempting to find geometry for {name}")
    for record in records:
        if name in record.attributes["name"].lower():
            res = record
            break
    if not res:
        warnings.warn(f"Unable to find Natural Earth shapefile for {name}")
    return res


def fill_lakes(
    cube,
    lake_name,
    fill_value,
):
    """
    Fill source type with the target type specified

    Parameters
    ----------
    cube : :class:`iris.cube.Cube`
        Source cube to which we want to have the specified source filled.
    lake_name : str
        Lake name used to constrain the cube to the relevant area.
    src_flag_meanings : str
        Source type name(s) lookup for the provided source cube.
    fill_value : int
        Fill with this value


    Returns
    -------
    : :class:`iris.cube.Cube`
        Source classification data.

    """

    # Fetch the geometry for the lake name specified.
    geom = get_lake_geom(lake_name)
    geom = geom.geometry

    lake_cube, extraction_geom, containment_geom, slices = extract_region_by_geometry(
        cube, geom
    )
    lake_cube.data = np.ma.array(lake_cube.data.astype("int8"))
    lake_data = lake_cube.data

    if 1 in lake_cube.shape:
        warnings.warn(
            f"Lake {lake_name} too small to be filled at this resolution "
            "Skipping."
        )
        return cube

    x, y = ants.utils.cube.horizontal_grid(lake_cube, dim_coords=True)
    xx, yy = np.meshgrid(x.points, y.points)
    # Use the original geometry rather than the containment_geom which has
    # a buffer we don't want here.
    mask_not_river = ~contains_xy(
        geom, xx, yy
    ) * ~np.ma.getmaskarray(lake_data)
    lake_data.mask = mask_not_river
    lake_data.data[:] = np.where(mask_not_river, lake_data.data[:], fill_value)

    # Remove the constraint (mask).
    lake_data.mask[mask_not_river] = False

    data = ants.utils.dask.deferred_data_update(cube.lazy_data(), lake_data, slices)
    # Creating a copy is necessary as the data is private and we cannot
    # subset a view of the cube.
    # https://github.com/SciTools/iris/pull/1992
    cube = cube.copy(data)

    return cube
