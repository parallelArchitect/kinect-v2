// Optional KinectTrace offline native geometry bridge.
// Uses libfreenect2 registration; no camera, replay, acquisition or GPU required.
#include <libfreenect2/registration.h>
#include <cmath>
#include <cstddef>
#include <exception>
#include <limits>

extern "C" int kinecttrace_depth_xyz(const float* depth_mm,
                                      const float* ir_values,
                                      const float* color_values,
                                      float* xyz_m) noexcept {
  if (!depth_mm || !ir_values || !color_values || !xyz_m) return 1;
  try {
    libfreenect2::Freenect2Device::IrCameraParams ir{};
    ir.fx=ir_values[0]; ir.fy=ir_values[1]; ir.cx=ir_values[2]; ir.cy=ir_values[3];
    ir.k1=ir_values[4]; ir.k2=ir_values[5]; ir.k3=ir_values[6];
    ir.p1=ir_values[7]; ir.p2=ir_values[8];
    libfreenect2::Freenect2Device::ColorCameraParams color{};
    color.fx=color_values[0]; color.fy=color_values[1];
    color.cx=color_values[2]; color.cy=color_values[3];
    color.shift_d=color_values[4]; color.shift_m=color_values[5];
    color.mx_x3y0=color_values[6]; color.mx_x0y3=color_values[7];
    color.mx_x2y1=color_values[8]; color.mx_x1y2=color_values[9];
    color.mx_x2y0=color_values[10]; color.mx_x0y2=color_values[11];
    color.mx_x1y1=color_values[12]; color.mx_x1y0=color_values[13];
    color.mx_x0y1=color_values[14]; color.mx_x0y0=color_values[15];
    color.my_x3y0=color_values[16]; color.my_x0y3=color_values[17];
    color.my_x2y1=color_values[18]; color.my_x1y2=color_values[19];
    color.my_x2y0=color_values[20]; color.my_x0y2=color_values[21];
    color.my_x1y1=color_values[22]; color.my_x1y0=color_values[23];
    color.my_x0y1=color_values[24]; color.my_x0y0=color_values[25];
    libfreenect2::Registration registration(ir, color);
    libfreenect2::Frame depth(512, 424, 4, nullptr, libfreenect2::Frame::Float);
    libfreenect2::Frame undistorted(512, 424, 4, nullptr, libfreenect2::Frame::Float);
    // libfreenect2 allocates its own frame memory, preserving caller evidence.
    for (size_t i=0; i<512u*424u; ++i)
      reinterpret_cast<float*>(depth.data)[i]=depth_mm[i];
    registration.undistortDepth(&depth, &undistorted);
    const float nan=std::numeric_limits<float>::quiet_NaN();
    const float* corrected=reinterpret_cast<const float*>(undistorted.data);
    for (int row=0; row<424; ++row) {
      for (int col=0; col<512; ++col) {
        size_t i=size_t(row)*512u+size_t(col), pos=i*3u;
        if (!std::isfinite(corrected[i]) || corrected[i]<=0.0f) {
          xyz_m[pos]=nan; xyz_m[pos+1]=nan; xyz_m[pos+2]=nan;
          continue;
        }
        float x=nan,y=nan,z=nan;
        registration.getPointXYZ(&undistorted, row, col, x,y,z);
        if (!std::isfinite(x)||!std::isfinite(y)||!std::isfinite(z)||z<=0.0f)
          x=y=z=nan;
        xyz_m[pos]=x; xyz_m[pos+1]=y; xyz_m[pos+2]=z;
      }
    }
    return 0;
  } catch (const std::exception&) { return 2; }
  catch (...) { return 3; }
}
