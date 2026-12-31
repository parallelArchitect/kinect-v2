/* Modified for KinectTrace distribution, 2026: this notice was added. Earlier upstream changes to this file have not been independently established. */
/*
 * This file is part of the OpenKinect Project. http://www.openkinect.org
 *
 * Copyright (c) 2014 individual OpenKinect contributors. See the CONTRIB file
 * for details.
 *
 * This code is licensed to you under the terms of the Apache License, version
 * 2.0, or, at your option, the terms of the GNU General Public License,
 * version 2.0. See the APACHE20 and GPL2 files for the text of the licenses,
 * or the following URLs:
 * http://www.apache.org/licenses/LICENSE-2.0
 * http://www.gnu.org/licenses/gpl-2.0.txt
 *
 * If you redistribute this file in source form, modified or unmodified, you
 * may:
 *   1) Leave this header intact and distribute it under the same terms,
 *      accompanying it with the APACHE20 and GPL20 files, or
 *   2) Delete the Apache 2.0 clause and accompany it with the GPL2 file, or
 *   3) Delete the GPL v2 clause and accompany it with the APACHE20 file
 * In all cases you must keep the copyright notice intact and include a copy
 * of the CONTRIB file.
 *
 * Binary distributions must follow the binary distribution requirements of
 * either License.
 */

/** @file transfer_pool.cpp Data transfer implementation. */

#include <libfreenect2/usb/transfer_pool.h>
#include <libfreenect2/usb/error.h>
#include <libfreenect2/logging.h>
#include <libfreenect2/timing.h>

#include <cstdlib>
#include <fstream>
#include <mutex>
#include <string>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstring>
#include <thread>
#include <functional>
#include <memory>
#include <map>
#include <vector>

namespace libfreenect2
{
namespace usb
{

namespace
{
// Opt-in stream-transfer evidence. No writes or allocations when disabled.
// This records libusb callback observations, NOT physical USB bus packets.
std::mutex& streamTraceMutex()
{
  static std::mutex mutex;
  return mutex;
}

std::string streamHex(const unsigned char* bytes, size_t n)
{
  static const char digits[] = "0123456789abcdef";
  std::string out;
  out.reserve(n * 2);
  for (size_t i = 0; i < n; ++i)
  {
    out.push_back(digits[bytes[i] >> 4]);
    out.push_back(digits[bytes[i] & 15]);
  }
  return out;
}

void traceStreamTransferSync(const libusb_transfer* t, const char* action,
                         uint64_t timestamp_us, int submit_result = 0)
{
  const char* path = std::getenv("KINECTTRACE_USB_STREAM_JSONL");
  if (path == NULL || *path == '\0' || t == NULL)
    return;
  const char* payload_opt = std::getenv("KINECTTRACE_USB_STREAM_PAYLOAD_HEX");
  const bool capture_payload = payload_opt != NULL && std::string(payload_opt) == "1";

  // Serialize the entire event: callbacks can execute on different threads.
  std::lock_guard<std::mutex> lock(streamTraceMutex());
  // Keep the forensic journal open across callbacks. Reopening it on every
  // USB completion performs thousands of synchronous open/close operations
  // per second on the libusb event thread, risking delayed resubmission.
  // The same mutex protects the stream and the batch counter.
  static std::ofstream out;
  static std::string active_path;
  static unsigned pending_events = 0;
  if (!out.is_open() || active_path != path)
  {
    if (out.is_open())
    {
      out.flush();
      out.close();
    }
    out.clear();
    out.open(path, std::ios::app | std::ios::binary);
    active_path = path;
    pending_events = 0;
  }
  if (!out)
  {
    LOG_ERROR << "KinectTrace stream evidence unavailable: cannot open output";
    return;
  }
  out << "{\"event\":\"usb_stream_transfer\",\"action\":\"" << action
      << "\",\"host_monotonic_us\":" << timestamp_us
      << ",\"endpoint\":" << unsigned(t->endpoint)
      << ",\"transfer_type\":" << unsigned(t->type)
      << ",\"transfer_status\":" << int(t->status)
      << ",\"submit_result\":" << submit_result
      << ",\"requested_bytes\":" << t->length
      << ",\"actual_bytes\":" << t->actual_length;

  // Failed whole-transfer callbacks can retain stale iso descriptors.
  // Never represent those descriptors as newly observed packet outcomes.
  if (t->type == LIBUSB_TRANSFER_TYPE_ISOCHRONOUS &&
      t->status == LIBUSB_TRANSFER_COMPLETED)
  {
    out << ",\"iso_packets\":[";
    size_t offset = 0;
    for (int i = 0; i < t->num_iso_packets; ++i)
    {
      const libusb_iso_packet_descriptor& pkt = t->iso_packet_desc[i];
      if (i) out << ',';
      out << "{\"index\":" << i << ",\"status\":" << int(pkt.status)
          << ",\"requested_bytes\":" << pkt.length
          << ",\"actual_bytes\":" << pkt.actual_length;
      if (capture_payload && pkt.status == LIBUSB_TRANSFER_COMPLETED &&
          pkt.actual_length <= pkt.length && t->buffer != NULL)
        out << ",\"payload_hex\":\"" << streamHex(t->buffer + offset, pkt.actual_length) << '"';
      out << '}';
      offset += pkt.length;
    }
    out << ']';
  }
  else if (capture_payload && t->status == LIBUSB_TRANSFER_COMPLETED &&
           t->actual_length >= 0 && t->actual_length <= t->length && t->buffer != NULL)
  {
    out << ",\"payload_hex\":\""
        << streamHex(t->buffer, size_t(t->actual_length)) << '"';
  }
  out << "}\n";
  ++pending_events;
  // Flush bounded batches; flush loss/error and shutdown observations at once.
  // No records are intentionally dropped. This is not an fsync guarantee:
  // a hard process or power failure can still truncate the journal tail.
  bool iso_error = false;
  if (t->type == LIBUSB_TRANSFER_TYPE_ISOCHRONOUS &&
      t->status == LIBUSB_TRANSFER_COMPLETED)
    for (int i = 0; i < t->num_iso_packets; ++i)
      if (t->iso_packet_desc[i].status != LIBUSB_TRANSFER_COMPLETED)
      {
        iso_error = true;
        break;
      }
  if (pending_events >= 32 || iso_error ||
      t->status != LIBUSB_TRANSFER_COMPLETED ||
      std::string(action) != "completion")
  {
    out.flush();
    pending_events = 0;
  }
  if (!out)
    LOG_ERROR << "KinectTrace stream evidence write failed";
}
// KINECTTRACE_ASYNC_USB_JOURNAL_V2
// Normal descriptor-only evidence never serializes JSON or writes to disk on
// the libusb callback thread. Explicit raw-payload mode retains the original
// synchronous behavior and may affect timing (do not use for throughput tests).
struct IsoObservation
{
  unsigned index, requested, actual;
  int status;
};

struct TransferObservation
{
  uint64_t timestamp_us;
  uint64_t dropped_before;
  unsigned endpoint, type;
  int status, submit_result, requested, actual;
  unsigned iso_count;
  char action[24];
  IsoObservation iso[64];
};

class AsyncUsbJournal
{
public:
  explicit AsyncUsbJournal(const std::string& path)
    : path_(path), head_(0), tail_(0), used_(0), pending_drops_(0),
      stopping_(false), worker_(&AsyncUsbJournal::drain, this)
  {
  }

  ~AsyncUsbJournal()
  {
    {
      std::lock_guard<std::mutex> lock(mutex_);
      stopping_ = true;
    }
    ready_.notify_one();
    worker_.join();
  }

  bool samePath(const char* path) const { return path_ == path; }

  void enqueue(const libusb_transfer* transfer, const char* action,
               uint64_t timestamp_us, int submit_result)
  {
    TransferObservation item = {};
    item.timestamp_us = timestamp_us;
    item.endpoint = unsigned(transfer->endpoint);
    item.type = unsigned(transfer->type);
    item.status = int(transfer->status);
    item.submit_result = submit_result;
    item.requested = transfer->length;
    item.actual = transfer->actual_length;
    std::strncpy(item.action, action, sizeof(item.action) - 1);

    if (transfer->type == LIBUSB_TRANSFER_TYPE_ISOCHRONOUS &&
        transfer->status == LIBUSB_TRANSFER_COMPLETED)
    {
      if (transfer->num_iso_packets < 0 || transfer->num_iso_packets > 64)
      {
        recordLoss(); // Never silently truncate a descriptor array.
        return;
      }
      item.iso_count = unsigned(transfer->num_iso_packets);
      for (unsigned i = 0; i < item.iso_count; ++i)
      {
        const libusb_iso_packet_descriptor& packet = transfer->iso_packet_desc[i];
        IsoObservation& result = item.iso[i];
        result.index = i;
        result.status = int(packet.status);
        result.requested = packet.length;
        result.actual = packet.actual_length;
      }
    }

    {
      std::lock_guard<std::mutex> lock(mutex_);
      if (used_ == capacity)
      {
        ++pending_drops_;
        dropped_.fetch_add(1, std::memory_order_relaxed);
        ready_.notify_one();
        return;
      }
      item.dropped_before = pending_drops_;
      pending_drops_ = 0;
      queue_[tail_] = item;
      tail_ = (tail_ + 1) % capacity;
      ++used_;
    }
    ready_.notify_one();
  }

private:
  static const size_t capacity = 4096;
  std::string path_;
  TransferObservation queue_[capacity];
  size_t head_, tail_, used_;
  uint64_t pending_drops_;
  bool stopping_;
  std::mutex mutex_;
  std::condition_variable ready_;
  std::atomic<uint64_t> dropped_{0};
  std::thread worker_;

  void recordLoss()
  {
    {
      std::lock_guard<std::mutex> lock(mutex_);
      ++pending_drops_;
      dropped_.fetch_add(1, std::memory_order_relaxed);
    }
    ready_.notify_one();
  }

  static void writeLoss(std::ofstream& out, uint64_t count)
  {
    // Strict USBTrace must reject incomplete journal coverage; this event
    // cannot be interpreted as a complete transfer observation.
    out << "{\"event\":\"usb_stream_trace_overflow\",\"dropped_callbacks\":"
        << count << "}\n";
    out.flush();
  }

  static void writeObservation(std::ofstream& out, const TransferObservation& item)
  {
    out << "{\"event\":\"usb_stream_transfer\",\"action\":\"" << item.action
        << "\",\"host_monotonic_us\":" << item.timestamp_us
        << ",\"endpoint\":" << item.endpoint
        << ",\"transfer_type\":" << item.type
        << ",\"transfer_status\":" << item.status
        << ",\"submit_result\":" << item.submit_result
        << ",\"requested_bytes\":" << item.requested
        << ",\"actual_bytes\":" << item.actual;
    if (item.type == LIBUSB_TRANSFER_TYPE_ISOCHRONOUS &&
        item.status == LIBUSB_TRANSFER_COMPLETED)
    {
      out << ",\"iso_packets\":[";
      for (unsigned i = 0; i < item.iso_count; ++i)
      {
        if (i) out << ',';
        const IsoObservation& packet = item.iso[i];
        out << "{\"index\":" << packet.index
            << ",\"status\":" << packet.status
            << ",\"requested_bytes\":" << packet.requested
            << ",\"actual_bytes\":" << packet.actual << '}';
      }
      out << ']';
    }
    out << "}\n";
  }

  void drain()
  {
    std::ofstream out(path_.c_str(), std::ios::app | std::ios::binary);
    if (!out)
      LOG_ERROR << "KINECTTRACE_USB_JOURNAL_INCOMPLETE cannot open " << path_;
    unsigned batch = 0;
    bool io_failed = !out;
    for (;;)
    {
      TransferObservation item = {};
      bool has_item = false;
      uint64_t trailing_drops = 0;
      {
        std::unique_lock<std::mutex> lock(mutex_);
        ready_.wait_for(lock, std::chrono::milliseconds(50), [this] {
          return used_ != 0 || pending_drops_ != 0 || stopping_;
        });
        if (used_)
        {
          item = queue_[head_];
          head_ = (head_ + 1) % capacity;
          --used_;
          has_item = true;
        }
        else if (pending_drops_)
        {
          trailing_drops = pending_drops_;
          pending_drops_ = 0;
        }
        else if (stopping_)
          break;
      }
      if (io_failed)
      {
        if (has_item || trailing_drops)
          dropped_.fetch_add(has_item ? 1 : trailing_drops,
                             std::memory_order_relaxed);
      }
      else if (has_item)
      {
        if (item.dropped_before) writeLoss(out, item.dropped_before);
        writeObservation(out, item);
        if (++batch >= 64 || item.status != LIBUSB_TRANSFER_COMPLETED ||
            std::strcmp(item.action, "completion") != 0)
        {
          out.flush();
          batch = 0;
        }
      }
      else if (trailing_drops)
        writeLoss(out, trailing_drops);
      else if (batch)
      {
        out.flush();
        batch = 0;
      }
      if (!io_failed && !out)
      {
        LOG_ERROR << "KINECTTRACE_USB_JOURNAL_INCOMPLETE write failure";
        io_failed = true;
        out.close();
      }
    }
    if (out) out.flush();
    if (dropped_.load(std::memory_order_relaxed))
      LOG_ERROR << "KINECTTRACE_USB_JOURNAL_INCOMPLETE dropped="
                << dropped_.load(std::memory_order_relaxed);
  }
};

void traceStreamTransfer(const libusb_transfer* transfer, const char* action,
                         uint64_t timestamp_us, int submit_result = 0)
{
  const char* path = std::getenv("KINECTTRACE_USB_STREAM_JSONL");
  if (path == NULL || *path == '\0' || transfer == NULL)
    return;
  const char* payload = std::getenv("KINECTTRACE_USB_STREAM_PAYLOAD_HEX");
  if (payload != NULL && std::strcmp(payload, "1") == 0)
  {
    traceStreamTransferSync(transfer, action, timestamp_us, submit_result);
    return;
  }
  static AsyncUsbJournal journal(path);
  if (!journal.samePath(path))
  {
    LOG_ERROR << "KINECTTRACE_USB_JOURNAL_INCOMPLETE path changed; refusing evidence";
    return;
  }
  journal.enqueue(transfer, action, timestamp_us, submit_result);
}
// KINECTTRACE_USB_DISPATCH_CANDIDATE_V1
// Research only. Own every completed transfer's bytes and ISO descriptors
// BEFORE returning its original buffer to libusb. One ordered worker per pool.
// The worker drains on stop; no callback data is silently discarded.
class BoundedUsbDispatch
{
public:
  typedef std::function<void(libusb_transfer*, uint64_t)> Processor;
  BoundedUsbDispatch(size_t transfer_bytes, int iso_packets, Processor processor)
    : capacity_(64), slots_(capacity_), head_(0), tail_(0), used_(0),
      stopping_(false), processor_(processor)
  {
    for (size_t i = 0; i < capacity_; ++i)
    {
      Slot& s = slots_[i];
      s.bytes.resize(transfer_bytes);
      s.transfer = libusb_alloc_transfer(iso_packets);
      if (!s.transfer)
        throw std::bad_alloc();
      s.transfer->buffer = s.bytes.data();
    }
    worker_ = std::thread(&BoundedUsbDispatch::drain, this);
  }
  ~BoundedUsbDispatch()
  {
    {
      std::lock_guard<std::mutex> lock(mutex_);
      stopping_ = true;
    }
    ready_.notify_one();
    if (worker_.joinable()) worker_.join();
    for (size_t i = 0; i < slots_.size(); ++i)
      if (slots_[i].transfer) libusb_free_transfer(slots_[i].transfer);
  }
  bool enqueue(const libusb_transfer* source, uint64_t timestamp)
  {
    std::lock_guard<std::mutex> lock(mutex_);
    if (stopping_ || used_ == capacity_) return false;
    Slot& slot = slots_[tail_];
    libusb_transfer* out = slot.transfer;
    if (source->length < 0 || size_t(source->length) > slot.bytes.size() ||
        source->num_iso_packets < 0 ||
        (source->type == LIBUSB_TRANSFER_TYPE_ISOCHRONOUS &&
         source->num_iso_packets > out->num_iso_packets)) return false;
    out->type = source->type;
    out->status = source->status;
    out->length = source->length;
    out->actual_length = source->actual_length;
    // The reserved libusb allocation has room for the original descriptor count.
    // Keep that original count: libusb_free_transfer owns this allocation.
    if (source->type == LIBUSB_TRANSFER_TYPE_ISOCHRONOUS)
      for (int i = 0; i < source->num_iso_packets; ++i)
        out->iso_packet_desc[i] = source->iso_packet_desc[i];
    if (source->status == LIBUSB_TRANSFER_COMPLETED && source->length)
      std::memcpy(slot.bytes.data(), source->buffer, size_t(source->length));
    slot.timestamp = timestamp;
    tail_ = (tail_ + 1) % capacity_;
    ++used_;
    ready_.notify_one();
    return true;
  }
private:
  struct Slot
  {
    std::vector<unsigned char> bytes;
    libusb_transfer* transfer = NULL;
    uint64_t timestamp = 0;
  };
  void drain()
  {
    for (;;)
    {
      Slot* slot = NULL;
      {
        std::unique_lock<std::mutex> lock(mutex_);
        ready_.wait(lock, [this] { return stopping_ || used_ != 0; });
        if (used_ == 0 && stopping_) return;
        slot = &slots_[head_];
      }
      // Keep this slot reserved until processing ends; writer cannot reuse it.
      processor_(slot->transfer, slot->timestamp);
      {
        std::lock_guard<std::mutex> lock(mutex_);
        head_ = (head_ + 1) % capacity_;
        --used_;
      }
    }
  }
  const size_t capacity_;
  std::vector<Slot> slots_;
  size_t head_, tail_, used_;
  bool stopping_;
  Processor processor_;
  std::mutex mutex_;
  std::condition_variable ready_;
  std::thread worker_;
};

std::mutex& dispatchRegistryMutex()
{
  static std::mutex mutex;
  return mutex;
}
std::map<TransferPool*, std::shared_ptr<BoundedUsbDispatch> >& dispatchRegistry()
{
  static std::map<TransferPool*, std::shared_ptr<BoundedUsbDispatch> > registry;
  return registry;
}
std::shared_ptr<BoundedUsbDispatch> findDispatch(TransferPool* owner)
{
  std::lock_guard<std::mutex> lock(dispatchRegistryMutex());
  std::map<TransferPool*, std::shared_ptr<BoundedUsbDispatch> >::iterator it =
    dispatchRegistry().find(owner);
  return it == dispatchRegistry().end() ? std::shared_ptr<BoundedUsbDispatch>() : it->second;
}
void stopDispatch(TransferPool* owner)
{
  std::shared_ptr<BoundedUsbDispatch> old;
  {
    std::lock_guard<std::mutex> lock(dispatchRegistryMutex());
    std::map<TransferPool*, std::shared_ptr<BoundedUsbDispatch> >::iterator it =
      dispatchRegistry().find(owner);
    if (it != dispatchRegistry().end())
    {
      old = it->second;
      dispatchRegistry().erase(it);
    }
  }
  old.reset(); // Drain and join before freeing callback targets.
}
} // anonymous namespace

TransferPool::TransferPool(libusb_device_handle* device_handle, unsigned char device_endpoint)
    : callback_(0), device_handle_(device_handle), device_endpoint_(device_endpoint), buffer_(0),
      buffer_size_(0), enable_submit_(false), stalled_transfers_(0), stall_logged_(false),
      disconnect_logged_(false), event_listener_(0)
{
}

TransferPool::~TransferPool()
{
  deallocate();
}

void TransferPool::enableSubmission()
{
  enable_submit_ = true;
}

void TransferPool::disableSubmission()
{
  enable_submit_ = false;
}

bool TransferPool::enabled()
{
  return enable_submit_;
}

void TransferPool::deallocate()
{
  stopDispatch(this);
  for (TransferQueue::iterator it = transfers_.begin(); it != transfers_.end(); ++it)
  {
    libusb_free_transfer(it->transfer);
  }
  transfers_.clear();

  if (buffer_ != 0)
  {
    delete[] buffer_;
    buffer_ = 0;
    buffer_size_ = 0;
  }
}

bool TransferPool::submit()
{
  if (!enable_submit_)
  {
    LOG_WARNING << "transfer submission disabled!";
    return false;
  }

  stalled_transfers_ = 0;
  stall_logged_ = false;
  disconnect_logged_ = false;

  // Stage copied USB deliveries before the first asynchronous submission.
  // Keep the proven ISO depth/IR parser on its original callback thread.
  // The V1 research dispatcher overflowed on endpoint 0x84 at startup.
  // Only bulk RGB transfers are staged to the worker in this candidate.
  if (!transfers_.empty() &&
      transfers_[0].transfer->type == LIBUSB_TRANSFER_TYPE_BULK &&
      !findDispatch(this))
  {
    const libusb_transfer* first = transfers_[0].transfer;
    std::shared_ptr<BoundedUsbDispatch> dispatch(new BoundedUsbDispatch(
      size_t(first->length),
      first->type == LIBUSB_TRANSFER_TYPE_ISOCHRONOUS ? first->num_iso_packets : 0,
      [this](libusb_transfer* copy, uint64_t timestamp) {
        this->processTransfer(copy, timestamp);
      }));
    std::lock_guard<std::mutex> lock(dispatchRegistryMutex());
    dispatchRegistry()[this] = dispatch;
  }

  size_t failcount = 0;
  for (size_t i = 0; i < transfers_.size(); ++i)
  {
    libusb_transfer* transfer = transfers_[i].transfer;
    transfers_[i].setStopped(false);

    int r = libusb_submit_transfer(transfer);
    if (r != LIBUSB_SUCCESS)
      traceStreamTransfer(transfer, "initial_submit_failed", monotonicTimeMicroseconds(), r);

    if (r != LIBUSB_SUCCESS)
    {
      LOG_ERROR << "failed to submit transfer: " << formatLibusbError(r);
      transfers_[i].setStopped(true);
      // count it as stalled so logStallIfComplete() still fires if the
      // remaining transfers die later
      stalled_transfers_++;
      failcount++;
    }
  }

  if (failcount == transfers_.size())
  {
    LOG_ERROR << "all submissions failed. Try debugging with environment variable: LIBUSB_DEBUG=3.";
    stopDispatch(this);
    return false;
  }

  return true;
}

void TransferPool::cancel()
{
  for (TransferQueue::iterator it = transfers_.begin(); it != transfers_.end(); ++it)
  {
    int r = libusb_cancel_transfer(it->transfer);

    if (r != LIBUSB_SUCCESS && r != LIBUSB_ERROR_NOT_FOUND)
    {
      LOG_ERROR << "failed to cancel transfer: " << formatLibusbError(r);
    }
  }

  for (;;)
  {
    libfreenect2::this_thread::sleep_for(libfreenect2::chrono::milliseconds(100));
    size_t stopped_transfers = 0;
    for (TransferQueue::iterator it = transfers_.begin(); it != transfers_.end(); ++it)
      stopped_transfers += it->getStopped();
    if (stopped_transfers == transfers_.size())
      break;
    LOG_INFO << "waiting for transfer cancellation";
    libfreenect2::this_thread::sleep_for(libfreenect2::chrono::milliseconds(1000));
  }
  stopDispatch(this); // Finish all copied data before stream teardown.
}

void TransferPool::setCallback(DataCallback* callback)
{
  callback_ = callback;
}

void TransferPool::setEventListener(TransferPoolEventListener* listener)
{
  event_listener_ = listener;
}

void TransferPool::allocateTransfers(size_t num_transfers, size_t transfer_size)
{
  buffer_size_ = num_transfers * transfer_size;
  buffer_ = new unsigned char[buffer_size_];
  transfers_.reserve(num_transfers);

  unsigned char* ptr = buffer_;

  for (size_t i = 0; i < num_transfers; ++i)
  {
    libusb_transfer* transfer = allocateTransfer();
    fillTransfer(transfer);

    transfers_.push_back(TransferPool::Transfer(transfer, this));

    transfer->dev_handle = device_handle_;
    transfer->endpoint = device_endpoint_;
    transfer->buffer = ptr;
    transfer->length = transfer_size;
    transfer->timeout = 1000;
    transfer->callback = (libusb_transfer_cb_fn)&TransferPool::onTransferCompleteStatic;
    transfer->user_data = &transfers_.back();

    ptr += transfer_size;
  }
}

void TransferPool::onTransferCompleteStatic(libusb_transfer* transfer)
{
  TransferPool::Transfer* t = reinterpret_cast<TransferPool::Transfer*>(transfer->user_data);
  t->pool->onTransferComplete(t);
}

void TransferPool::onTransferComplete(TransferPool::Transfer* t)
{
  const uint64_t arrival_timestamp_us = monotonicTimeMicroseconds();
  traceStreamTransfer(t->transfer, "completion", arrival_timestamp_us);

  if (t->transfer->status == LIBUSB_TRANSFER_CANCELLED)
  {
    t->setStopped(true);
    return;
  }

  if (t->transfer->status == LIBUSB_TRANSFER_NO_DEVICE)
  {
    // The device is gone; resubmitting can never succeed. Do not process the
    // transfer: libusb (and the macOS backend) does not rewrite
    // iso_packet_desc[] when a transfer completes with NO_DEVICE, so the
    // descriptors still carry the previous round's COMPLETED statuses and the
    // buffer its already-delivered bytes — processing here would re-emit stale
    // duplicate packets to the stream parser at disconnect.
    if (!disconnect_logged_)
    {
      disconnect_logged_ = true;
      LOG_ERROR << "usb transfer failed: device disconnected";
      if (event_listener_ != 0)
        event_listener_->onTransferPoolEvent(TransferPoolEventListener::UsbDeviceDisconnected,
                                             device_endpoint_);
    }
    t->setStopped(true);
    stalled_transfers_++;
    logStallIfComplete();
    return;
  }

  if (t->transfer->status != LIBUSB_TRANSFER_COMPLETED)
  {
    // transient errors (timeout, io, overflow) happen under bus pressure;
    // the transfer is resubmitted below, so only note it at debug level
    LOG_DEBUG << "usb transfer status " << t->transfer->status << ", resubmitting";
  }

  // ISO startup is latency- and ordering-sensitive. Preserve the validated
  // inline parser path rather than queue depth/IR on another thread.
  // This branch must run BEFORE the bulk queue lookup/overflow handling.
  if (t->transfer->type == LIBUSB_TRANSFER_TYPE_ISOCHRONOUS)
  {
    processTransfer(t->transfer, arrival_timestamp_us);
  }
  else
  {
    // Own the bulk bytes before returning the original buffer to libusb.
    std::shared_ptr<BoundedUsbDispatch> dispatch = findDispatch(this);
    if (!dispatch || !dispatch->enqueue(t->transfer, arrival_timestamp_us))
    {
      LOG_ERROR << "KINECTTRACE_USB_DISPATCH_OVERFLOW: refusing to silently lose transfer evidence";
      enable_submit_ = false;
      t->setStopped(true);
      if (event_listener_ != 0)
        event_listener_->onTransferPoolEvent(TransferPoolEventListener::AllTransfersStalled,
                                             device_endpoint_);
      return;
    }
  }

  if (!enable_submit_)
  {
    t->setStopped(true);
    return;
  }

  // resubmit self; an immediate retry cannot succeed where this attempt
  // failed (the conditions that clear a transient submit error require
  // event-loop progress, which is blocked while this callback runs)
  int r = libusb_submit_transfer(t->transfer);
  if (r != LIBUSB_SUCCESS)
    traceStreamTransfer(t->transfer, "resubmit_failed", monotonicTimeMicroseconds(), r);

  if (r != LIBUSB_SUCCESS)
  {
    LOG_ERROR << "failed to submit transfer: " << formatLibusbError(r);
    t->setStopped(true);
    stalled_transfers_++;
    logStallIfComplete();
  }
}

void TransferPool::logStallIfComplete()
{
  if (!stall_logged_ && !disconnect_logged_ && enable_submit_ &&
      stalled_transfers_ >= transfers_.size())
  {
    stall_logged_ = true;
    LOG_ERROR << "all usb transfers on endpoint 0x" << std::hex << int(device_endpoint_) << std::dec
              << " have stopped; the stream is stalled. Stop and close the "
                 "device, then reopen it (replug or reset the Kinect if "
                 "reopening fails). Common causes: USB3 bandwidth "
                 "or power limits, flaky cables/adapters, or VM USB "
                 "passthrough.";
    if (event_listener_ != 0)
      event_listener_->onTransferPoolEvent(TransferPoolEventListener::AllTransfersStalled,
                                           device_endpoint_);
  }
}

BulkTransferPool::BulkTransferPool(libusb_device_handle* device_handle,
                                   unsigned char device_endpoint)
    : TransferPool(device_handle, device_endpoint)
{
}

BulkTransferPool::~BulkTransferPool() {}

void BulkTransferPool::allocate(size_t num_transfers, size_t transfer_size)
{
  allocateTransfers(num_transfers, transfer_size);
}

libusb_transfer* BulkTransferPool::allocateTransfer()
{
  return libusb_alloc_transfer(0);
}

void BulkTransferPool::fillTransfer(libusb_transfer* transfer)
{
  transfer->type = LIBUSB_TRANSFER_TYPE_BULK;
}

void BulkTransferPool::processTransfer(libusb_transfer* transfer, uint64_t arrival_timestamp_us)
{
  if (transfer->status != LIBUSB_TRANSFER_COMPLETED)
    return;

  if (callback_)
    callback_->onDataReceived(transfer->buffer, transfer->actual_length, arrival_timestamp_us);
}

IsoTransferPool::IsoTransferPool(libusb_device_handle* device_handle, unsigned char device_endpoint)
    : TransferPool(device_handle, device_endpoint), num_packets_(0), packet_size_(0)
{
}

IsoTransferPool::~IsoTransferPool() {}

void IsoTransferPool::allocate(size_t num_transfers, size_t num_packets, size_t packet_size)
{
  num_packets_ = num_packets;
  packet_size_ = packet_size;

  allocateTransfers(num_transfers, num_packets_ * packet_size_);
}

libusb_transfer* IsoTransferPool::allocateTransfer()
{
  return libusb_alloc_transfer(num_packets_);
}

void IsoTransferPool::fillTransfer(libusb_transfer* transfer)
{
  transfer->type = LIBUSB_TRANSFER_TYPE_ISOCHRONOUS;
  transfer->num_iso_packets = num_packets_;

  libusb_set_iso_packet_lengths(transfer, packet_size_);
}

void IsoTransferPool::processTransfer(libusb_transfer* transfer, uint64_t arrival_timestamp_us)
{
  // KINECTTRACE_ISO_ERROR_BOUNDARY_V1
  // A failed whole transfer can retain ISO descriptors and old buffer data.
  // Never forward those bytes as newly acquired hardware evidence.
  if (transfer->status != LIBUSB_TRANSFER_COMPLETED)
  {
    if (callback_)
      callback_->onDataReceived(NULL, 0, arrival_timestamp_us);
    return;
  }

  unsigned char* ptr = transfer->buffer;
  for (size_t i = 0; i < num_packets_; ++i)
  {
    const libusb_iso_packet_descriptor& packet = transfer->iso_packet_desc[i];
    if (packet.status == LIBUSB_TRANSFER_COMPLETED &&
        packet.actual_length <= packet.length)
    {
      // A completed zero-byte ISO slot carries no data. The depth parser
      // reserves a zero-length callback for an explicit loss/reset boundary;
      // forwarding an empty success would incorrectly discard partial data.
      if (callback_ && packet.actual_length != 0)
        callback_->onDataReceived(ptr, packet.actual_length,
                                  arrival_timestamp_us);
    }
    else
    {
      // Explicitly discard the unfinished depth subsequence. The parser's
      // next valid footer starts fresh; incomplete frames stay incomplete.
      // Preserve the failure in the existing USB stream journal.
      if (callback_)
        callback_->onDataReceived(NULL, 0, arrival_timestamp_us);
    }
    // Fixed ISO slots are advanced EVEN when a packet fails.
    ptr += packet.length;
  }
}

} /* namespace usb */
} /* namespace libfreenect2 */
