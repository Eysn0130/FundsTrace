/* W2 stand-in for an ordinary crash: an access violation (SEH), which a Job with
   DIE_ON_UNHANDLED_EXCEPTION ends without Windows Error Reporting. */
int main(void)
{
    volatile int *p = 0;
    *p = 1;
    return 3;
}
