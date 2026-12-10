#!/usr/bin/env python
import xarray as xr
import numpy as np
from matplotlib import pyplot as plt
import os
from scipy.ndimage import binary_dilation
import esmpy
import argparse


CALVING_DIR = '/g/data/qv56/replicas/input4MIPs/CMIP6Plus/OMIP/MRI/MRI-JRA55-do-1-6-0/landIce/day/licalvf/gr/v20240531'
RUNOFF_DIR = '/g/data/qv56/replicas/input4MIPs/CMIP6Plus/OMIP/MRI/MRI-JRA55-do-1-6-0/land/day/friver/gr/v20240531'

parser = argparse.ArgumentParser()
parser.add_argument('--ancil-dir', required=True,
                    help="The ancillary directory.",)
parser.add_argument('--calving-pattern-fp', required=True,
                    help="The filepath of the OM3 calving flux weights.",)
parser.add_argument('--rof2ocn-weights-fp', required=True,
                    help="The filepath of the OM3 rof2ocn remapping weights.",)
parser.add_argument('--ocn-mesh-fp', required=True,
                    help="The filepath of the ocean mesh.",)
parser.add_argument('--rof-mesh-fp', required=True,
                    help="The filepath of the OM3 rof mesh.",)

args = parser.parse_args()
ancil_dir = args.ancil_dir
calving_pattern_fp = args.calving_pattern_fp
rof2ocn_weights_fp = args.rof2ocn_weights_fp
ocn_mesh_fp = args.ocn_mesh_fp
rof_mesh_fp = args.rof_mesh_fp


def fill_land(mask, land_mask):
  # takes a binary mask
  # fill lands points adjacent to true points
  # repeats until steady state reached
  while True:
    new_mask = binary_dilation(mask).astype(mask.dtype) * land_mask

    if np.allclose(new_mask, mask):
        break
    else:
        mask = new_mask

  return mask


def coastal_masks(land_mask, nx, ny):
  # set a point in Greenland to be true
  greenland_mask = np.zeros_like(land_mask)
  greenland_mask[int(ny * 1000 / 1152), int(nx * 1000 / 1440)] = 1.0
  greenland_mask = fill_land(greenland_mask, land_mask)
  greenland_coastal_mask = binary_dilation(greenland_mask).astype(greenland_mask.dtype) - greenland_mask

  antarctic_mask = np.zeros_like(land_mask)
  antarctic_mask[0, :] = 1.0
  antarctic_mask = fill_land(antarctic_mask, land_mask)
  antarctic_coastal_mask = binary_dilation(antarctic_mask).astype(antarctic_mask.dtype) - antarctic_mask
  return greenland_coastal_mask, antarctic_coastal_mask


def map_runoff_to_ocean(
    river_runoff_monthly,
    rof_mesh, ocn_mesh,
    rof2ocn_weights_fp
):

  scrfield = esmpy.Field(rof_mesh, meshloc=esmpy.api.constants.MeshLoc.ELEMENT)
  tmpfield = esmpy.Field(ocn_mesh, meshloc=esmpy.api.constants.MeshLoc.ELEMENT)
  dstfield = esmpy.Field(ocn_mesh, meshloc=esmpy.api.constants.MeshLoc.ELEMENT)

  out = []
  rof2ocn = None
  ocn2ocn = None

  for month in range(12):

    scrfield.data[:] = river_runoff_monthly.isel(month=month).data.ravel()
    tmpfield.data[:] = 0.0
    dstfield.data[:] = 0.0

    if rof2ocn is None:
      rof2ocn = esmpy.Regrid(
        scrfield,
        tmpfield,
        regrid_method=esmpy.RegridMethod.CONSERVE,
      )
    else:
      rof2ocn(scrfield, tmpfield)

    if ocn2ocn is None:
      ocn2ocn = esmpy.api.regrid.RegridFromFile(tmpfield, dstfield, filename=rof2ocn_weights_fp)
    else:
      ocn2ocn(tmpfield, dstfield)

    out.append(np.copy(dstfield.data))

  return out


def combine_basal_and_calving(
  calving_weights, remapped_river_runoff_monthly,
  greenland_coastal_mask, antarctic_coastal_mask,
  ocn_area
  ):
  new_spreading = calving_weights.copy(deep=True)
  nx, ny = len(calving_weights.rof_nx), len(calving_weights.rof_ny)

  for month in range(12):
      runoff_month = remapped_river_runoff_monthly[month].reshape((ny, nx))
      calving_month = calving_weights.pattern_Forr_rofi.isel(time=month).data

      sh_normalisation = (calving_month * ocn_area)[:ny//2].sum()
      sh_normalisation /= (runoff_month * antarctic_coastal_mask * ocn_area).sum()

      nh_normalisation = (calving_month * ocn_area)[ny//2:].sum()
      nh_normalisation /= (runoff_month * greenland_coastal_mask * ocn_area).sum()

      new_spreading.pattern_Forr_rofi.data[month] += sh_normalisation * runoff_month * antarctic_coastal_mask
      new_spreading.pattern_Forr_rofi.data[month] += nh_normalisation * runoff_month * greenland_coastal_mask

  new_spreading = new_spreading.rename_vars(dict(pattern_Forr_rofi='pattern_Faoa_rofi'))

  return new_spreading



if __name__ == "__main__":
  # load OM3 calving spreading
  calving_weights = xr.load_dataset(
    calving_pattern_fp,
    decode_times=xr.coders.CFDatetimeCoder(use_cftime=True)
  )
  nx, ny = len(calving_weights.rof_nx), len(calving_weights.rof_ny)

  # load meshes
  ocn_mesh_ds = xr.load_dataset(ocn_mesh_fp)
  ocn_mask = ocn_mesh_ds.elementMask.data.reshape((ny, -1))
  land_mask = 1 - ocn_mask
  ocn_area = ocn_mesh_ds.elementArea.data.reshape((ny, -1))

  ocn_mesh = esmpy.Mesh(
  filetype=esmpy.api.constants.FileFormat.ESMFMESH,
  filename=ocn_mesh_fp
  )

  rof_mesh = esmpy.Mesh(
  filetype=esmpy.api.constants.FileFormat.ESMFMESH,
  filename=rof_mesh_fp
  )

  # get Greenland and Antartic coastal mask (ocn points touching coast)
  greenland_coastal_mask, antarctic_coastal_mask = coastal_masks(land_mask, nx, ny)

  # calculate monthly OM3 runoff on ocean grid
  fps = [
      os.path.join(RUNOFF_DIR, f'friver_input4MIPs_atmosphericState_OMIP_MRI-JRA55-do-1-6-0_gr_{year}0101-{year}1231.nc')
      for year in range(1958, 2024)
  ]
  ds = xr.open_mfdataset(fps)
  river_runoff_monthly = ds.friver.groupby("time.month").mean(dim="time").compute()
  remapped_river_runoff_monthly = map_runoff_to_ocean(
    river_runoff_monthly, rof_mesh, ocn_mesh, rof2ocn_weights_fp
  )

  # combine calving with basal
  new_spreading = combine_basal_and_calving(
    calving_weights, remapped_river_runoff_monthly,
    greenland_coastal_mask, antarctic_coastal_mask, ocn_area
  )

  out_fp = os.path.join(ancil_dir, 'access-cm3-rofi-climatology.nc')
  new_spreading.to_netcdf(out_fp)
