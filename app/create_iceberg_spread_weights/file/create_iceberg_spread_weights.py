#!/usr/bin/env python
import xarray as xr
import os
import numpy as np
import esmpy
import argparse


EARTH_RADIUS = 6371229.0

parser = argparse.ArgumentParser()
parser.add_argument('--ancil_dir', required=True,
                    help="The ancillary directory.",)
parser.add_argument('--iceberg_weights_fp', required=True,
                    help="The filepath of the input iceberg flux weights.",)
parser.add_argument('--iceberg_weights_grid_fp', required=True,
                    help="The filepath of the grid of the input iceberg flux weights.",)
parser.add_argument('--landfrac', required=True,
                    help="The filepath of the land fraction netCDF file",)
parser.add_argument('--um_mesh', required=True,
                    help="The filepath of the um_mesh.nc file",)

args = parser.parse_args()

ancil_dir = args.ancil_dir
iceberg_weights_fp = args.iceberg_weights_fp
iceberg_weights_grid_fp = args.iceberg_weights_grid_fp


def create_um_mesh(nlat, nlon, um_mesh_path):
  # load UM mesh file and create element areas
  dx = 360 / nlon
  dy = 180 / nlat

  element_lat = (np.arange(nlat) + 0.5) * dy  - 90
  element_lat = element_lat[:, None] * np.ones(nlon)[None, :]

  pi_over_180 = np.pi / 180
  element_areas = dx * pi_over_180 * (
      np.sin((element_lat + 0.5 * dy) * pi_over_180) - np.sin((element_lat - 0.5 * dy) * pi_over_180)
  )

  um_mesh = esmpy.api.mesh.Mesh(
    filename=um_mesh_path,
    filetype=esmpy.api.constants.FileFormat.ESMFMESH
  )

  areacella = element_areas * EARTH_RADIUS**2

  return um_mesh, areacella


def create_iceberg_spread_weights(iceberg_flux_weights_cice_grid, landfrac, um_mesh, ocn_mesh):

	atm_field = esmpy.Field(um_mesh, meshloc=esmpy.api.constants.MeshLoc.ELEMENT)
	atm_field.data[:] = 0.0

	ocn_field = esmpy.Field(ocn_mesh, meshloc=esmpy.api.constants.MeshLoc.ELEMENT)
	ocn_field.data[:] = iceberg_flux_weights_cice_grid.data.ravel()

	ocn_to_atm_cons = esmpy.api.regrid.Regrid(
		ocn_field, atm_field,
		unmapped_action=esmpy.api.constants.UnmappedAction.IGNORE,
		regrid_method=esmpy.api.constants.RegridMethod.CONSERVE,
		norm_type=esmpy.api.constants.NormType.DSTAREA
	)

	mask = atm_field.data.reshape(landfrac.shape)
	mask = (mask > 0) & (landfrac < 1.0)

	area = ((1.0 - landfrac) * areacella * mask).sum()
	weights = mask / area

	return weights


def save_iceberg_spread_weights(out_fp, wts_nth, wts_sth):

    nlat, nlon = wts_nth.shape
    dlon = 360 / nlon
    dlat = 180 / nlat
    lat = (-90.0 + 0.5 * dlat) + np.arange(nlat) * dlat
    lon = 0.5 * dlon + np.arange(nlon) * dlon

    lat_coord = xr.DataArray(
        dims=['lat'],
        coords=dict(lat=lat),
        data=lat,
        attrs=dict(standard_name='latitude', units='degrees_north')
    )

    lon_coord = xr.DataArray(
        dims=['lon'],
        coords=dict(lon=lon),
        data=lon,
        attrs=dict(standard_name='longitude', units='degrees_east')
    )

    wts_sth_da = xr.DataArray(
        data=wts_sth,
        dims=["lat", "lon"],
        coords=dict(
            lat=lat_coord,
            lon=lon_coord,
        )
    )

    wts_nth_da = xr.DataArray(
        data=wts_nth,
        dims=["lat", "lon"],
        coords=dict(
            lat=lat_coord,
            lon=lon_coord,
        )
    )

    ds = xr.Dataset(dict(wts_sth=wts_sth_da, wts_nth=wts_nth_da))
    ds.to_netcdf(out_fp)


def check_iceberg_ocn_mesh_consistent(iceberg_flux_weights_cice_grid, ocn_mesh):

    # check ocn mesh and iceberg flux weights have the same coordinate layout
    # ocean mesh contains latitude longitude coordinates in 1D arrays of size (nlat * nlon)
    # iceberg flux weights contains tri-polar coordinates in 1D arrays of size (nlat) and (nlon)
    # tripolar and lat-long agree on Southern Hemisphere

    centre_coords = ocn_mesh.coords[1]
    nlat, nlon = iceberg_flux_weights_cice_grid.msk_nth.shape
    centre_lon = centre_coords[0].reshape((nlat, nlon))
    centre_lat = centre_coords[1].reshape((nlat, nlon))

    # check that the coordinates agree on southern hemisphere
    # and that the ocean mesh has (nlat, nlon) layout - longitude first
    assert np.allclose(centre_lat[:nlat//2], iceberg_flux_weights_cice_grid.GRID_Y_T.data[:nlat//2, None])
    assert ((centre_lon[:nlat//2] - iceberg_flux_weights_cice_grid.GRID_X_T.data[None]) % 360 == 0).all()


if __name__ == '__main__':

    print('Loading input data')

    landfrac = xr.load_dataset(args.landfrac).land_area_fraction.data

    ocn_mesh = esmpy.api.mesh.Mesh(
        filename=iceberg_weights_grid_fp,
        filetype=esmpy.api.constants.FileFormat.ESMFMESH
    )

    iceberg_flux_weights_cice_grid = xr.load_dataset(iceberg_weights_fp)
    check_iceberg_ocn_mesh_consistent(iceberg_flux_weights_cice_grid, ocn_mesh)

    nlat, nlon = landfrac.shape
    um_mesh, areacella = create_um_mesh(nlat, nlon, args.um_mesh)

    print('Creating weights')

    wts_sth = create_iceberg_spread_weights(
        iceberg_flux_weights_cice_grid.msk_sth, landfrac, um_mesh, ocn_mesh
        )

    wts_nth = create_iceberg_spread_weights(
        iceberg_flux_weights_cice_grid.msk_nth, landfrac, um_mesh, ocn_mesh
        )

    out_fp = os.path.join(ancil_dir, 'iceberg_spread_weights.nc')
    save_iceberg_spread_weights(out_fp, wts_nth, wts_sth)
    print('Done.')
