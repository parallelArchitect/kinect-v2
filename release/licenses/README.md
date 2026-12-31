# Native Runtime & Third-Party Licenses

KinectTrace separates its SDK licensing from the licensing of
native runtime components and third-party dependencies.

## Component Licensing

| Component | License | Documentation |
|---|---|---|
| KinectTrace SDK | MIT | [License](../../LICENSE) |
| KinectTrace native capture bridge | MIT | [License](kinecttrace/LICENSE) · [Attribution](kinecttrace/NOTICE) |
| KinectTrace native Geometry extension | MIT | [License](kinecttrace/LICENSE) |
| libfreenect2 | Apache 2.0 (selected distribution license) | [License](libfreenect2/APACHE20) · [Upstream licensing](libfreenect2/LICENSE) |
| Third-party components | Respective upstream licenses | [Dependency notices](libfreenect2/depends/LICENSES.txt) · [nlohmann MIT](libfreenect2/third_party/nlohmann/LICENSE.MIT) |

## Native Driver

KinectTrace distributes a modified libfreenect2 runtime.

- [Modification notice](libfreenect2/MODIFICATIONS.txt)
- [Upstream contributors](libfreenect2/CONTRIB)
- [Alternative upstream GPL 2.0 license](libfreenect2/GPL2)

## Attribution

The KinectTrace native capture bridge was developed by
parallelArchitect and is distributed under the MIT License.

Third-party components retain their respective copyright
notices and licensing terms.

This index is not an exhaustive inventory of external dependencies.

## External Dependencies

Python and system dependencies retain their respective upstream licenses.

The optional live acquisition environment uses Ultralytics YOLO,
which is subject to AGPL-3.0 or applicable Enterprise licensing terms.
KinectTrace's MIT license does not override these obligations.

See [Ultralytics Licensing](https://www.ultralytics.com/license).

External system libraries are not included in the native runtime archive.
