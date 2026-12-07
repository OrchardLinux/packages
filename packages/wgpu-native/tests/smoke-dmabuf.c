#include <dlfcn.h>
#include <stdio.h>
#include "wgpu.h"
#include "wgpu_dmabuf.h"

int main(void)
{
    void *lib = dlopen("libwgpu_native.so.0", RTLD_NOW | RTLD_LOCAL);
    if (!lib) {
        fprintf(stderr, "%s\n", dlerror());
        return 1;
    }
    const char *symbols[] = {
        "wgpuCreateInstance", "wgpuInstanceRequestAdapter", "wgpuDeviceCreateTexture",
        "wgpuQueueSubmit", "wgpuDevicePoll",
        "wgpu_dmabuf_adapter_get_drm_render_node", "wgpu_dmabuf_device_create_texture",
        "wgpu_dmabuf_queue_export_sync_fd", "wgpu_dmabuf_device_supports_linear_storage",
    };
    for (size_t i = 0; i < sizeof(symbols) / sizeof(*symbols); ++i) {
        if (!dlsym(lib, symbols[i])) {
            fprintf(stderr, "%s\n", dlerror());
            return 1;
        }
    }
    return dlclose(lib) != 0;
}
