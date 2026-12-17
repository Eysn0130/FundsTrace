/* W2 item 9 stand-in: crashes with a fail-fast exception, which WER takes whatever the process set. */
#include <windows.h>

int main(void)
{
    RaiseFailFastException(NULL, NULL, 0);
    return 3;
}
